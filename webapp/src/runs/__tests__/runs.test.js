/**
 * The Runs page's logic: its address, the experiments' tree, the table's columns, sorting and best values, and the
 * groups' mean and range. Run with: cd webapp && npm test -- runs
 */
import { DEFAULT_DAYS, has_runs_page, level_search, remembered_query, runs_home_url, runs_path, runs_state, runs_url } from '../state';
import { ancestors, build_tree, experiment_of, find_node, relative_experiment, with_opened } from '../tree';
import {
  best_groups, best_values, by_interest, code_hint, code_text, code_texts, commit_page_url, run_code, display_labels, duration_seconds, first_sort, format_duration, group_metric, group_runs, group_title, ids_between, metric_columns,
  metric_direction, metric_keys, python_snippet, sort_runs,
} from '../table';
import { group_band, group_traces, highlight_update, runs_axis } from '../../viewers/series/comparison';

describe('the address', () => {
  it('has defaults that stay out of links', () => {
    const state = runs_state('');
    expect(state).toMatchObject({ scope: 'all', days: DEFAULT_DAYS, status: [], ci: false, q: '', selected: [], run: null, lines: 'runs', sort: null, metrics: undefined });
    expect(state.hidden).toEqual(new Set());
    expect(runs_url({ pathname: '/a/runs', search: '' }, { scope: 'all', days: DEFAULT_DAYS, ci: false, hidden: [], lines: 'runs' }).search).toBe('');
    // each series by its own axis, else by step
    expect(state.series.x).toBeUndefined();
  });

  it("shows all the runs of an experiment, and a project's latest, unless people choose", () => {
    expect(runs_state('', 'backbone/lr-sweep')).toMatchObject({ days: 3650, has_days: false });
    // with the CI's, what the server gives
    expect(runs_state('?ci=1', 'backbone/lr-sweep').days).toBe(90);
    expect(runs_state('?days=30', 'backbone/lr-sweep')).toMatchObject({ days: 30, has_days: true });
    const at = (pathname, search = '') => ({ pathname, search });
    // links say what isn't the default of their level
    expect(runs_url(at('/a/runs/x'), { days: 30 }).search).toBe('?days=30');
    expect(runs_url(at('/a/runs/x', '?days=7'), { days: 3650 }).search).toBe('');
    expect(runs_url(at('/a/runs'), { days: 3650 }).search).toBe('?days=3650');
    expect(runs_url(at('/group/runs/repo/runs/', '?days=7'), { days: 30 }).search).toBe('');
    // the days of one experiment aren't the project's
    expect(remembered_query({ days: 7, scope: 'mine' }, 'x')).toEqual({ scope: 'mine' });
  });

  it('keeps the horizontal axis chosen: step, time or a series', () => {
    expect(runs_state('?x=train/epoch').series.x).toBe('train/epoch');
    expect(runs_state('?x=step').series.x).toBe('step');
    expect(runs_url({ pathname: '/a/runs', search: '' }, { series: { x: 'train/epoch' } }).search).toBe('?x=train%2Fepoch');
    expect(runs_url({ pathname: '/a/runs', search: '?x=time' }, { series: { x: undefined } }).search).toBe('');
  });

  it('reads and writes everything people choose', () => {
    const search = '?scope=mine&days=7&status=running,pending&ci=1&q=lr%3D0.01&hidden=3,4&selected=5&group_by=lr&lines=mean&metrics=val/loss,val/mAP&sort=-metrics.val/mAP&run=5&vs=6&smoothing=0.6&log=1&x=time';
    const state = runs_state(search);
    expect(state).toMatchObject({
      scope: 'mine', days: 7, status: ['running', 'pending'], ci: true, q: 'lr=0.01', selected: [5], group_by: 'lr', lines: 'mean',
      metrics: ['val/loss', 'val/mAP'], sort: { key: 'metrics.val/mAP', desc: true }, run: 5, compare: 6,
      series: { smoothing: 0.6, log: true, x: 'time' },
    });
    expect([...state.hidden]).toEqual([3, 4]);
    // written back the same
    const { search: written } = runs_url({ pathname: '/a/runs', search: '' }, { ...state, hidden: state.hidden });
    expect(runs_state(written)).toEqual(state);
  });

  it("doesn't use the commit page's keys for what differs", () => {
    // ?compare= is the commit page's other references
    expect(runs_state('?compare=6').compare).toBe(null);
    expect(runs_url({ pathname: '/p/runs', search: '' }, { compare: 6 }).search).toBe('?vs=6');
  });

  it('keeps the filters when going to another level, not what was opened or selected', () => {
    expect(level_search({ pathname: '/p/runs/a', search: '?q=lr&run=4&vs=5&selected=1,2&hidden=3&days=7' })).toBe('?q=lr&days=7');
  });

  // nginx takes 8 KB for the method, the path and the query
  const many = (n, letter = 'a') => Array.from({ length: n }, (_, i) => `${letter}${String(i).padStart(15, 'x').replace(/[0189]/g, d => 'opqr'['0189'.indexOf(d)])}`);
  const go = (location, changes) => { const { state, ...url } = runs_url(location, changes); return { ...url, state }; };
  const read = ({ search, state }) => runs_state(search, '', state);

  it("keeps the ids of many runs out of the link, which then says how many it doesn't name", () => {
    const few = go({ pathname: '/p/runs', search: '?q=lr' }, { selected: many(200) });
    expect(few.state).toBeUndefined();
    expect(runs_state(few.search)).toMatchObject({ selected: many(200), not_in_link: { selected: 0, hidden: 0 }, lost: { selected: 0, hidden: 0 } });

    const lots = go(few, { selected: many(5000) });
    expect(lots.search).toBe('?q=lr&nb_selected=5000');
    // the browser keeps them for this tab: reloads and Back find them
    expect(read(JSON.parse(JSON.stringify(lots)))).toMatchObject({ selected: many(5000), not_in_link: { selected: 5000, hidden: 0 }, lost: { selected: 0, hidden: 0 } });
    // the link opened elsewhere
    expect(runs_state(lots.search)).toMatchObject({ selected: [], lost: { selected: 5000, hidden: 0 } });

    // whatever changes next, they stay, and come back to the link once they fit
    const smoothed = go(lots, { lines: 'mean' });
    expect(read(smoothed)).toMatchObject({ selected: many(5000), lines: 'mean' });
    const ticked_off = go(smoothed, { selected: many(3) });
    expect(ticked_off).toEqual({ pathname: '/p/runs', search: `?q=lr&lines=mean&selected=${many(3).join('%2C')}`, state: undefined });
  });

  it('moves only the ids that are too many, of the rows ticked and of the runs hidden', () => {
    const both = go({ pathname: '/p/runs', search: '' }, { selected: many(10), hidden: many(900, 'b') });
    expect(both.search).toBe(`?selected=${many(10).join('%2C')}&nb_hidden=900`);
    expect([...read(both).hidden]).toEqual(many(900, 'b'));
    const all = go(both, { selected: many(800) });
    expect(all.search).toBe('?nb_hidden=900&nb_selected=800');
    expect(read(all)).toMatchObject({ selected: many(800), hidden: new Set(many(900, 'b')) });
    // none of them is about another level
    expect(level_search({ ...all, search: `${all.search}&q=lr` })).toBe('?q=lr');
  });

  it("still says what a link doesn't name after other changes, until people choose runs", () => {
    const opened = { pathname: '/p/runs', search: '?nb_selected=5000&nb_hidden=400' };
    const filtered = go(opened, { q: 'lr' });
    expect(read(filtered).lost).toEqual({ selected: 5000, hidden: 400 });
    expect(read(go(filtered, { selected: many(1) })).lost).toEqual({ selected: 0, hidden: 400 });
    expect(go(filtered, { selected: [], hidden: [] }).search).toBe('?q=lr');
    expect(runs_state('?nb_selected=many').lost).toEqual({ selected: 0, hidden: 0 });
  });

  it('keeps the address under what servers take, with links from before', () => {
    const before = { pathname: '/p/runs', search: `?selected=${many(350).join(',')}` };
    expect(read(before).selected).toHaveLength(350);
    for (const n of [250, 300, 320, 400, 450])
      expect(runs_url(before, { selected: many(n), hidden: many(n, 'b') }).search.length).toBeLessThanOrEqual(6000);
  });

  it('says which projects have the page', () => {
    expect(has_runs_page({ data: { has_runs_from_code: true } })).toBe(true);
    expect(has_runs_page({ data: {} })).toBe(false);
  });

  it('takes exact dates instead of the last days, and the reverse', () => {
    expect(runs_state('?from=2026-12-01&to=2026-12-05')).toMatchObject({ from: '2026-12-01', to: '2026-12-05', days: DEFAULT_DAYS });
    expect(runs_state('?from=soon&to=2026-13-45')).toMatchObject({ from: '', to: '' });
    const at = search => ({ pathname: '/a/runs', search });
    expect(runs_url(at('?days=7&q=lr'), { from: '2026-12-01', to: '2026-12-05' }).search).toBe('?q=lr&from=2026-12-01&to=2026-12-05');
    expect(runs_url(at('?from=2026-12-01&to=2026-12-05'), { days: 7 }).search).toBe('?days=7');
    expect(runs_url(at('?from=2026-12-01&to=2026-12-05'), { days: DEFAULT_DAYS }).search).toBe('');
  });

  it('comes back as people left it, without the filters of one question', () => {
    const remembered = { ...remembered_query({ scope: 'mine' }), ...remembered_query({ days: 7, q: 'lr', selected: [1] }) };
    expect(runs_home_url('a/b', remembered)).toBe('/a/b/runs?scope=mine&days=7');
    // back to the defaults
    expect(runs_home_url('a/b', { ...remembered, ...remembered_query({ scope: 'all', days: DEFAULT_DAYS }) })).toBe('/a/b/runs');
    expect(runs_home_url('a/b', undefined)).toBe('/a/b/runs');
  });

  it('ignores what makes no sense', () => {
    expect(runs_state('?days=5000').days).toBe(3650);
    expect(runs_state('?status=missed').status).toEqual(['missed']);
    expect(runs_state('?days=-3&status=done&run=abc&smoothing=2&scope=team')).toMatchObject({ days: DEFAULT_DAYS, status: [], run: null, scope: 'all', series: { smoothing: 0 } });
  });

  it('has a path per level of the tree', () => {
    expect(runs_path('kitefin/detector')).toBe('/kitefin/detector/runs');
    expect(runs_path('kitefin/detector', 'backbone/lr sweep#2')).toBe('/kitefin/detector/runs/backbone/lr%20sweep%232');
    expect(runs_url({ pathname: '/p/runs/a', search: '?q=x&run=4' }, { experiment: 'b/c', run: null }, { project: 'p' })).toEqual({ pathname: '/p/runs/b/c', search: '?q=x' });
  });
});

describe('the tree of experiments', () => {
  const rows = [
    { experiment: 'backbone/lr-sweep', runs: 6, running: 1, failed: 1, missed: 2, batches: 2, latest: '2026-11-17T10:00:00Z', users: ['alice', 'bob'] },
    { experiment: 'backbone/lr-sweep/warmup', runs: 2, running: 0, failed: 0, batches: 1, latest: '2026-11-17T11:00:00Z', users: ['bob'] },
    { experiment: 'backbone/resnet', runs: 3, batches: 1, latest: '2026-11-10T10:00:00Z', users: ['alice'] },
    { experiment: 'quantization/int8/calibration', runs: 2, batches: 1, latest: '2026-11-12T10:00:00Z', users: ['carol'] },
    { experiment: 'nightly | v2', runs: 1, batches: 1, latest: '2026-11-01T10:00:00Z', users: [] },
  ];
  const tree = build_tree(rows);

  it('folds names by their slashes, with the counts of everything under each level', () => {
    expect(tree.totals.runs).toBe(14);
    const backbone = find_node(tree, 'backbone');
    expect(backbone.totals).toMatchObject({ runs: 11, running: 1, failed: 1, missed: 2, latest: '2026-11-17T11:00:00Z' });
    expect([...backbone.totals.users]).toEqual(['alice', 'bob']);
    // the latest first
    expect(backbone.children.map(node => node.name)).toEqual(['lr-sweep', 'resnet']);
    const sweep = find_node(tree, 'backbone/lr-sweep');
    expect(sweep.own.runs).toBe(6);
    expect(sweep.totals.runs).toBe(8);
    expect(sweep.children.map(node => node.path)).toEqual(['backbone/lr-sweep/warmup']);
  });

  it('merges levels with a single child, like folders in code editors', () => {
    expect(tree.children.map(node => node.name)).toEqual(['backbone', 'quantization/int8/calibration', 'nightly | v2']);
    // their address still finds them
    expect(find_node(tree, 'quantization').path).toBe('quantization/int8/calibration');
    expect(build_tree(rows, { compact: false }).children.map(node => node.name)).toContain('quantization');
  });

  it('says which levels to open, and names runs under a level', () => {
    expect(ancestors(tree, 'backbone/lr-sweep/warmup')).toEqual(['backbone', 'backbone/lr-sweep']);
    expect(relative_experiment('backbone/lr-sweep/warmup', 'backbone/lr-sweep')).toBe('warmup');
    expect(relative_experiment('backbone/lr-sweep', 'backbone/lr-sweep')).toBe('');
    expect(relative_experiment('backbone/lr-sweep', '')).toBe('backbone/lr-sweep');
  });

  it('names experiments like the server', () => {
    expect(experiment_of('@alice| backbone/lr-sweep')).toBe('backbone/lr-sweep');
    expect(experiment_of('nightly | v2')).toBe('nightly | v2');
  });

  it('only folds slashes', () => {
    expect(find_node(tree, 'nightly | v2').own.runs).toBe(1);
    expect(build_tree([{ experiment: 'a//b/', runs: 1 }]).children[0].path).toBe('a/b');
  });
});

const run = (id, params, metrics, extra = {}) => ({
  id, configurations: ['base.yaml', params], extra_parameters: {}, metrics, data: { sdk: {} },
  batch: { label: `@alice| sweep`, experiment: 'sweep', user_name: 'alice' }, commit: { id: `${id}`.repeat(8), authored_datetime: `2026-11-1${id}` },
  started_at: `2026-11-17T0${id}:00:00Z`, finished_at: `2026-11-17T0${id}:30:00Z`, ...extra,
});

describe('the table', () => {
  const runs = [
    run(1, { lr: 0.1 }, { 'val/loss': 0.5, 'val/mAP': 0.3, lr: 0, 'train/loss': 0.4, 'system/gpu': 10 }),
    run(2, { lr: 0.01 }, { 'val/loss': 0.4, 'val/mAP': 0.35, lr: 0, 'train/loss': 0.45 }),
    run(3, { lr: 0.001 }, { 'val/loss': 0.6, 'val/mAP': 0.2, lr: 0 }, { is_pending: true, is_running: true, finished_at: null }),
  ];

  it('shows the metrics people look at first', () => {
    expect(by_interest(['lr', 'system/gpu', 'train/loss', 'val/mAP', 'val/loss', 'other'])).toEqual(['val/loss', 'val/mAP', 'train/loss', 'other', 'lr', 'system/gpu']);
    expect(metric_keys(runs)).toEqual(['val/loss', 'val/mAP', 'train/loss', 'lr', 'system/gpu']);
    // a metric named like a parameter has the parameter's column
    expect(metric_columns(runs, { params: ['lr'] })).toEqual(['val/loss', 'val/mAP', 'train/loss', 'system/gpu']);
    expect(metric_columns(runs, { metrics: { main_metrics: ['val/mAP', 'missing'] } })).toEqual(['val/mAP']);
    expect(metric_keys(runs, { main_metrics: ['val/mAP'] })).toEqual(['val/mAP', 'val/loss', 'train/loss', 'lr', 'system/gpu']);
    expect(metric_columns(runs, { chosen: ['lr'] })).toEqual(['lr']);
  });

  it('knows or guesses which way is better', () => {
    expect(metric_direction('val/loss')).toEqual({ smaller: true, guessed: true });
    expect(metric_direction('val/mAP')).toEqual({ smaller: false, guessed: true });
    expect(metric_direction('mAP@0.5')).toEqual({ smaller: false, guessed: true });
    expect(metric_direction('val/mAP', { smaller_is_better: true, declared: true })).toEqual({ smaller: true, guessed: false });
    expect(metric_direction('weird')).toEqual({ smaller: null, guessed: true });
    expect(best_values(runs, ['val/loss', 'val/mAP', 'weird', 'system/gpu'])).toEqual({ 'val/loss': 0.4, 'val/mAP': 0.35 });
  });

  it('sorts, the missing values last', () => {
    expect(sort_runs(runs, { key: 'metrics.val/loss', desc: false }).map(r => r.id)).toEqual([2, 1, 3]);
    expect(sort_runs(runs, { key: 'metrics.train/loss', desc: true }).map(r => r.id)).toEqual([2, 1, 3]);
    expect(sort_runs(runs, { key: 'params.lr', desc: false }).map(r => r.id)).toEqual([3, 2, 1]);
    expect(sort_runs(runs, { key: 'status', desc: false }).map(r => r.id)).toEqual([3, 1, 2]);
    // a run that misses its targets is between those that went fine and the failed
    expect(sort_runs([...runs, { id: 4, is_failed: true }, { id: 5, missed: [{ reason: 'too dark' }] }], { key: 'status', desc: true }).map(r => r.id)).toEqual([4, 5, 1, 2, 3]);
    expect(first_sort('metrics.val/mAP')).toEqual({ key: 'metrics.val/mAP', desc: true });
    expect(first_sort('name')).toEqual({ key: 'name', desc: false });
  });

  it('never says that a run that failed is the best', () => {
    const runs = [{ id: 'a', metrics: { loss: 0.1 }, is_failed: true }, { id: 'b', metrics: { loss: 0.3 } }, { id: 'c', metrics: { loss: 0.2 } }];
    expect(best_values(runs, ['loss'])).toEqual({ loss: 0.2 });
  });

  it('never says that a run that diverged is the best, nor first', () => {
    const run = (id, loss, not_finite) => ({ id, metrics: { loss }, data: { not_finite } });
    const diverged = run('a', 0.01, { loss: 120 });
    const runs = [diverged, run('b', 0.3), run('c', 0.2, { other: 3 })];
    expect(best_values(runs, ['loss'])).toEqual({ loss: 0.2 });
    expect(sort_runs(runs, { key: 'metrics.loss', desc: false }).map(r => r.id)).toEqual(['c', 'b', 'a']);
    expect(sort_runs(runs, { key: 'metrics.loss', desc: true }).map(r => r.id)).toEqual(['b', 'c', 'a']);
  });

  it('ticks the rows between two', () => {
    const ids = ['a', 'b', 'c', 'd'];
    expect(ids_between(ids, 'b', 'd')).toEqual(['b', 'c', 'd']);
    expect(ids_between(ids, 'd', 'b')).toEqual(['b', 'c', 'd']);
    // the first was filtered out since
    expect(ids_between(ids, 'z', 'c')).toEqual(['c']);
  });

  it('says how long runs ran, and still run', () => {
    expect(duration_seconds(runs[0])).toBe(1800);
    expect(duration_seconds(runs[2], Date.parse('2026-11-17T04:00:00Z'))).toBe(3600);
    expect(duration_seconds({})).toBe(null);
    expect([42, 723, 3 * 3600 + 300, 2 * 86400 + 4 * 3600].map(format_duration)).toEqual(['42s', '12m 3s', '3h 05m', '2d 4h']);
  });

  it('names runs by what tells them apart, else by their parameters', () => {
    expect(display_labels(runs)).toEqual({ 1: 'lr=0.1', 2: 'lr=0.01', 3: 'lr=0.001' });
    // alone, nothing differs: not "train/coco"
    expect(display_labels([{ ...runs[0], test_input_path: 'train/coco' }])).toEqual({ 1: 'lr=0.1' });
    expect(display_labels([{ ...runs[0], test_input_path: 'train/coco' }, { ...runs[0], id: 9, test_input_path: 'train/coco' }])).toEqual({ 1: 'lr=0.1', 9: 'lr=0.1 · #9' });
  });

  it('groups runs by a parameter', () => {
    expect(group_runs([...runs, run(4, { lr: 0.1 }, {})], 'lr').map(g => [g.value, g.runs.map(r => r.id)])).toEqual([['0.1', [1, 4]], ['0.01', [2]], ['0.001', [3]]]);
  });

  it('groups runs by commit, experiment, person or day', () => {
    const some = [
      { ...run(1, {}, {}), batch: { experiment: 'a/b', user_name: 'alice' }, commit: { id: 'a'.repeat(40), message: 'Try a warmup\n\ndetails' } },
      { ...run(2, {}, {}), batch: { experiment: 'a/b', user_name: 'bob' }, commit: { id: 'b'.repeat(40), message: '' } },
    ];
    expect(group_runs(some, '@commit').map(g => g.value)).toEqual(['a'.repeat(40), 'b'.repeat(40)]);
    expect(group_runs(some, '@experiment').map(g => [g.value, g.runs.length])).toEqual([['a/b', 2]]);
    expect(group_runs(some, '@user').map(g => g.value)).toEqual(['alice', 'bob']);
    expect(group_title('@commit', 'a'.repeat(40), some[0])).toBe('aaaaaaa · Try a warmup');
    expect(group_title('@day', '2026-12-05')).toBe('Dec 5, 2026');
    expect(group_title('lr', '0.1')).toBe('lr = 0.1');
    expect(group_title('@user', '—')).toBe('No person');
  });

  describe('their code', () => {
    const head = 'c'.repeat(40);
    const with_code = (id, sha256, local_changes = {}) => run(id, {}, {}, { commit: { id: head }, data: { sdk: { script: 'train.py' }, local_changes: {
      dirty: !!sha256, head, sha256: sha256?.padEnd(64, '0'), files_total: 2, added: 4, deleted: 2,
      files: sha256 ? [{ path: 'uv.lock', status: 'M', added: 3, deleted: 1 }, { path: 'src/train.py', status: 'M', added: 1, deleted: 1 }] : [], ...local_changes,
    } } });
    const ci = run(8, {}, {}, { commit: { id: head }, data: {}, batch: { origin: 'ci' } });

    it('names the file that matters first, and tells apart edits that read the same', () => {
      const runs = [with_code(1, 'aaaaaaa'), with_code(2, 'aaaaaaa'), with_code(3, null)];
      expect(code_texts(runs)).toEqual({ 1: 'train.py +1 −1, 1 more file', 2: 'train.py +1 −1, 1 more file', 3: '' });
      expect(code_texts([...runs, with_code(4, 'bbbbbbb')])).toMatchObject({ 1: 'train.py +1 −1, 1 more file · aaaaaaa', 4: 'train.py +1 −1, 1 more file · bbbbbbb' });
      expect(code_hint(runs[0])).toBe('Not in the commit: 2 files, +4 −2\nsrc/train.py\nuv.lock');
    });

    it('groups the runs that ran the same code', () => {
      const runs = [with_code(1, 'aaaaaaa'), with_code(2, 'bbbbbbb'), with_code(3, 'aaaaaaa'), with_code(4, null), ci, run(6, {}, {}), with_code(7, null, { dirty: null })];
      const groups = group_runs(runs, '@code');
      // the CI runs the commit as it is. Runs that can't say what they ran aren't said to have run the same thing
      expect(groups.map(group => group.runs.map(r => r.id))).toEqual([[1, 3], [2], [4, 8], [6, 7]]);
      expect(groups.map(group => group_title('@code', group.value, group.runs[0]))).toEqual([
        'train.py +1 −1, 1 more file · aaaaaaa · on ccccccc', 'train.py +1 −1, 1 more file · bbbbbbb · on ccccccc', 'As committed · ccccccc', 'Unknown code',
      ]);
    });

    it('knows runs from before local changes were recorded', () => {
      expect(run_code(run(1, {}, {}, { data: { dirty: true } }))).toMatchObject({ dirty: true, key: null });
      expect(code_text(run(1, {}, {}, { data: { dirty: true } }))).toBe('changed');
      expect(run_code(run(1, {}, {}))).toMatchObject({ dirty: null, key: null });
    });
  });

  it("gives a group's mean and spread, without the runs that failed, diverged or still run", () => {
    const group = [
      run(1, {}, { loss: 1 }), run(2, {}, { loss: 3 }),
      run(3, {}, { loss: 100 }, { is_failed: true }), run(4, {}, { loss: 100 }, { is_pending: true }),
      run(5, {}, { loss: 100 }, { data: { not_finite: { loss: 7 } } }),
    ];
    expect(group_metric(group, 'loss')).toEqual({ mean: 2, spread: Math.SQRT2, count: 2, diverged: 1 });
    // one run has no spread, none no mean
    expect(group_metric(group.slice(0, 1), 'loss')).toMatchObject({ mean: 1, spread: null });
    expect(group_metric(group.slice(2, 3), 'loss')).toMatchObject({ mean: null, count: 0 });
    const groups = [{ value: 'a', runs: group }, { value: 'b', runs: [run(6, {}, { loss: 1.5 })] }];
    expect(best_groups(groups, ['loss'])).toEqual({ loss: 1.5 });
    expect(best_groups(groups.slice(0, 1), ['loss'])).toEqual({});
  });

  it('leaves where the training is out of the columns, unless there is nothing else', () => {
    expect(metric_columns([run(1, {}, { epoch: 3, lr: 0.1, loss: 1 })])).toEqual(['loss']);
    expect(metric_columns([run(1, {}, { epoch: 3 })])).toEqual(['epoch']);
  });

  it('keeps what people filter on in the names, also when all the runs share it', () => {
    const some = [run(1, { lr: 0.1, seed: 0 }, {}), run(2, { lr: 0.1, seed: 1 }, {})];
    expect(Object.values(display_labels(some))[0]).not.toContain('lr');
    expect(Object.values(display_labels(some, { q: 'lr>=0.1 -warmup' })).every(label => label.includes('lr=0.1'))).toBe(true);
  });

  it('links to the run on its commit page, compared with another', () => {
    expect(commit_page_url('kitefin/detector', runs[0])).toBe('/kitefin/detector/commit/11111111?batch=%40alice%7C%20sweep&filter=id%3A1&selected_views=visualizations');
    expect(commit_page_url('p', runs[0], runs[1])).toContain('reference=22222222&batch_ref=%40alice%7C%20sweep&filter_ref=id%3A2');
  });

  it('names runs by their public id in the address, or by their integer id', () => {
    const state = runs_state('?run=abcdefghijklmnop&vs=7&selected=abcdefghijklmnop,12,nope,0123456789abcdef');
    expect(state.run).toBe('abcdefghijklmnop');
    expect(state.compare).toBe(7);
    expect(state.selected).toEqual(['abcdefghijklmnop', 12]);
  });

  it('writes the Python that reads the runs shown', () => {
    const code = python_snippet({ project: 'kitefin/detector', experiment: 'backbone/lr-sweep', state: runs_state('?scope=mine&days=7&status=failed&q=lr') });
    expect(code).toContain('qb.runs(project="kitefin/detector", experiment="backbone/lr-sweep", since=7, scope="mine", status="failed", filter="lr")');
    // the CI's runs, only when the page shows them, like qaboard.runs()
    expect(python_snippet({ project: 'p', experiment: '', state: runs_state('?ci=1') })).toContain('include_ci=True');
    const dates = python_snippet({ project: 'p', experiment: '', state: runs_state('?from=2026-12-01&to=2026-12-05') });
    expect(dates).toContain('import datetime');
    expect(dates).toContain('since=datetime.date(2026, 12, 1), until=datetime.date(2026, 12, 5)');
  });
});

describe('the experiment opened, in the tree', () => {
  it('has the counts of all its runs, also when the tree only has the latest', () => {
    const rows = [{ experiment: 'a/x', runs: 1 }, { experiment: 'a/x/y', runs: 1 }, { experiment: 'a/xy', runs: 4 }];
    const opened = [{ experiment: 'a/x', runs: 10 }, { experiment: 'a/x/z', runs: 5 }];
    expect(with_opened(rows, opened, 'a/x')).toEqual([rows[2], ...opened]);
    // not known yet, or deleted
    expect(with_opened(rows, undefined, 'a/x')).toEqual(rows);
    expect(with_opened(undefined, null, '')).toEqual([]);
  });
});

describe('the mean and range of a group', () => {
  const series = (step, value) => ({ step, time: step, value, points: step.length });

  it('averages the runs where they have values, between their points', () => {
    const band = group_band([series([0, 10, 20], [1, 3, 5]), series([0, 20], [3, 7]), series([0, 10], [2, NaN])]);
    expect(band.x).toEqual([0, 10, 20]);
    // at 10, the second run is between its points: 5
    expect(band.mean).toEqual([2, (3 + 5) / 2, 6]);
    expect(band.min).toEqual([1, 3, 5]);
    expect(band.max).toEqual([3, 5, 7]);
    expect(band.count).toEqual([3, 2, 2]);
  });

  it('draws a line and a band per group, and highlights a group', () => {
    const runs = [{ id: 1, model: { series: { loss: series([0, 1], [1, 2]) } } }, { id: 2, model: { series: { loss: series([0, 1], [3, 4]) } } }, { id: 3, model: { series: { loss: series([0], [9]) } } }];
    const groups = [{ value: '0.1', label: 'lr=0.1', style: { color: '#2d72d2' }, ids: [1, 2] }, { value: '1', label: 'lr=1', style: { color: '#d1980b' }, ids: [3] }];
    const traces = group_traces('loss', { groups, runs, hidden: new Set(), options: { x: 'step', smoothing: 0 } });
    expect(traces.map(t => [t.run, !!t.is_band, t.name])).toEqual([['group:0.1', true, undefined], ['group:0.1', true, undefined], ['group:0.1', false, 'lr=0.1 (2 runs)'], ['group:1', false, 'lr=1 (1 run)']]);
    expect(traces[2].y).toEqual([2, 3]);
    expect(traces[1].fill).toBe('tonexty');
    expect(highlight_update(traces, 'group:1')['line.width']).toEqual([0, 0, 2, 3]);
    // hidden runs leave their group
    expect(group_traces('loss', { groups, runs, hidden: new Set([1, 3]), options: { x: 'step' } }).map(t => t.name)).toEqual(['lr=0.1 (1 run)']);
  });

  it('averages the runs by the axis their series declare', () => {
    // run 1 logged its epochs every 2 steps, run 2 every 3: by epoch they line up
    const runs = [
      { id: 1, model: { series: { loss: { ...series([2, 4], [4, 2]), axis: 'epoch', x: [1, 2] } } } },
      { id: 2, model: { series: { loss: { ...series([3, 6], [6, 4]), axis: 'epoch', x: [1, 2] } } } },
    ];
    const groups = [{ value: 'a', label: 'a', style: { color: '#2d72d2' }, ids: [1, 2] }];
    const line = group_traces('loss', { groups, runs, hidden: new Set(), options: { smoothing: 0 } }).find(t => !t.is_band);
    expect([line.x, line.y]).toEqual([[1, 2], [5, 3]]);
    expect(runs_axis('loss', runs, undefined)).toBe('epoch');
    expect(runs_axis('loss', runs, 'time')).toBe('time');
  });
});
