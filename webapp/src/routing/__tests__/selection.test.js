// The selection (commits, batches, filters, views...) is derived from the URL, and changed by navigating.
// What we write in the URL must read back the same.
import { selection_from_url, shared_selection, parse_query, url_for_selection, route_info, latest_selection, project_url, updateSelected } from '../selection';
import { date_range_from_query, parse_local_date, format_local_date } from '../../utils/dateRange';
import { show_reference, add_reference, remove_reference, swap_with_top, move_reference, duplicate_reference, rename_reference, toggle_together, set_together_mode, set_base, update_reference, reference_names, reference_colors, side_colors, switch_new_and_reference, resolved_selection } from '../../comparison/references';
import { vi } from 'vitest';
import { matchRoutes } from '../router';
import { route_paths } from '../route_paths';
import { history } from '../router';
import { track } from '../../telemetry/analytics';

vi.mock('../../telemetry/analytics', () => ({ track: vi.fn() }));

const routes = Object.values(route_paths).map(path => ({ path }));

const select = url => {
  const { pathname, search } = new URL(url, 'http://localhost');
  return selection_from_url(matchRoutes(routes, pathname).match, search);
};

// Applies changes to the selection, then reads it back from the new URL
const roundtrip = (url, changes) => {
  const { pathname, search } = new URL(url, 'http://localhost');
  const next = url_for_selection(changes, { pathname, search });
  return { url: `${next.pathname}?${next.search}`, selected: select(`${next.pathname}?${next.search}`) };
};


describe('reading the selection from the URL', () => {
  test('repeated text parameters are read as one text', () => {
    const s = select('/group/repo/commit/abc123?filter=a&filter=b&filter_ref=c&filter_ref=d&search=e&search=f');
    expect(s.filter_batch_new).toBe('a b');
    expect(s.filter_batch_ref).toBe('c d');
    expect(s.search).toBe('e f');
  });

  test('commit page', () => {
    const s = select('/group/repo/commit/abc123?reference=def456&batch=tuning&filter=scene&batch_ref=default&new_project=group/other');
    expect(s.project).toBe('group/repo');
    expect(s.route.is_commit).toBe(true);
    expect(s.new_commit_id).toBe('abc123');
    expect(s.ref_commit_id).toBe('def456');
    expect(s.selected_batch_new).toBe('tuning');
    expect(s.filter_batch_new).toBe('scene');
    expect(s.new_project).toBe('group/other');
    expect(s.ref_project).toBe('group/repo');
  });

  test('the run people are on stays in the URL, but on other commits', () => {
    const run = 'abcdefgh234567xy';
    const run_after = changes => parse_query(new URL(roundtrip(`/p/commit/abc?run=${run}`, changes).url, 'http://localhost').search).run;
    expect(run_after({ selected_views: 'visualizations' })).toBe(run);
    expect(run_after({ new_commit_id: 'abc' })).toBe(run);
    expect(run_after({ new_commit_id: 'def' })).toBe(undefined);
  });

  test('what the URL did not change is the same object: what shows it does not render again', () => {
    const match = { path: route_paths.commit, params: { project_id: 'p', name: 'abc' } };
    const from = '&from=2026-01-01&to=2026-02-01';
    const before = shared_selection(match, `?reference=def&compare=x${from}`);
    expect(shared_selection(match, `?reference=def&compare=x${from}&run=12`)).toBe(before);
    const after = shared_selection(match, `?reference=def&compare=x${from}&filter=a`);
    expect(after).not.toBe(before);
    expect(after.filter_batch_new).toBe('a');
    expect(after.references).toBe(before.references);
    expect(after.date_range).toBe(before.date_range);
    expect(shared_selection(match, '?reference=other').references).not.toBe(before.references);
  });

  test('defaults', () => {
    const s = select('/group/repo/commit');
    expect(s.new_commit_id).toBe(null);
    expect(s.ref_commit_id).toBe(null);
    expect(s.selected_batch_new).toBe('default');
    expect(s.filter_batch_new).toBe('');
    // the default order of what runs are sorted by, see selectors/sorting.js
    expect(s.sort_order).toBeUndefined();
    expect(s.selected_views).toBeUndefined();
    expect(s.selected_metrics).toBeUndefined();
  });

  test('branches and committers come from the path', () => {
    expect(select('/group/repo/commits/feature/x').branch).toBe('feature/x');
    expect(select('/group/repo/history/master').branch).toBe('master');
    expect(select('/group/repo/committer/Alice%20Smith').committer).toBe('Alice Smith');
    expect(select('/group/repo').branch).toBe(null);
  });

  test('views are normalized: older ids and underscores read as the views\' ids', () => {
    expect(select('/p/commit/a?selected_views=output_list').selected_views).toEqual(['visualizations']);
    expect(select('/p/commit/a?selected_views=bit_accuracy').selected_views).toEqual(['output-files']);
    expect(select('/p/commit/a?selected_views=table-kpi&selected_views=table-compare').selected_views).toEqual(['metrics-table', 'metrics-diff']);
    expect(select('/p/commit/a?selected_views=groups').selected_views).toEqual(['test-lists']);
    expect(select('/p/commit/a?selected_views=optimization').selected_views).toEqual(['tuning-analysis']);
    expect(select('/p/commit/a?selected_views=parameters').selected_views).toEqual(['artifacts']);
    expect(select('/p/commit/a?selected_views=local_changes').selected_views).toEqual(['local-changes']);
    expect(select('/p/commit/a?selected_views=tuning').selected_views).toEqual(['tuning']);
    expect(select('/p/commit/a').selected_views).toBeUndefined();
    // names no view: like without any
    expect(select('/p/commit/a?selected_views=nonsense').selected_views).toBeUndefined();
    expect(select('/p/commit/a?selected_views=nonsense&selected_views=logs').selected_views).toEqual(['logs']);
  });

  test('routes', () => {
    expect(route_info("/:project_id+/commits/:name+")).toMatchObject({ is_commits: true, is_commit: false, is_list: true });
    expect(route_info("/:project_id+/committer/:committer+")).toMatchObject({ is_committer: true, is_commit: false });
    expect(route_info("/:project_id+/commit/:name+")).toMatchObject({ is_commit: true, is_list: false });
    expect(route_info("/:project_id+/history/:name+")).toMatchObject({ is_history: true, is_commit: false });
    expect(route_info("/:project_id+/access")).toMatchObject({ is_access: true, is_project_admin: false, section: null, is_list: false });
    // the project's other Admin pages, with the section the URL gives
    expect(route_info(route_paths.project_admin, { project_id: 'group/repo', section: 'gate' })).toMatchObject({ is_project_admin: true, section: 'gate', is_access: false, is_list: false });
    expect(route_info(route_paths.project_admin, { project_id: 'group/repo', section: 'audit' })).toMatchObject({ is_project_admin: true, section: 'audit' });
  });
});


describe('a parameter that is there twice', () => {
  const at = search => selection_from_url({ path: route_paths.commit, params: { project_id: 'p', name: 'abc' } }, search);
  it('is its first value, where there can be only one', () => {
    const twice = Object.entries({
      reference: 'ref_commit_id', batch: 'selected_batch_new', batch_ref: 'selected_batch_ref', label: 'label_new', label_ref: 'label_ref', sort_by: 'sort_by',
      group_by: 'group_by', new_project: 'new_project', ref_project: 'ref_project', branch: 'branch', committer: 'committer',
    });
    for (const [name, field] of twice)
      expect([name, at(`?${name}=a&${name}=b`)[field]]).toEqual([name, 'a']);
    expect(at('?reference=a&reference=b&batch_ref=c&batch_ref=d').references[0]).toMatchObject({ commit_id: 'a', batch: 'c' });
    expect(at('?compare[0][commit]=a&compare[0][batch]=b&compare[0][batch]=c').references[1]).toMatchObject({ commit_id: 'a', batch: 'b' });
  });
  it('is nothing when it is not a text', () => {
    expect(at('?batch[x]=1&label[x]=1&reference[x]=1')).toMatchObject({ selected_batch_new: 'default', label_new: '', ref_commit_id: null });
  });
});

describe('changing the selection', () => {
  test('selecting a commit goes to its page', () => {
    const { url, selected } = roundtrip('/group/repo?search=x', { new_commit_id: 'abc', ref_commit_id: 'def' });
    expect(url.startsWith('/group/repo/commit/abc?')).toBe(true);
    expect(selected.new_commit_id).toBe('abc');
    expect(selected.ref_commit_id).toBe('def');
  });

  test('on lists of commits, selecting a commit stays on the page', () => {
    const { url, selected } = roundtrip('/group/repo/history/master', { new_commit_id: 'abc' });
    expect(url).toBe('/group/repo/history/master?commit=abc');
    expect(selected.new_commit_id).toBe('abc');
    expect(selected.branch).toBe('master');
  });

  test('the page type comes from the routes, not from words in the URL', () => {
    expect(roundtrip('/p/commits/fix/commit', { new_commit_id: 'abc' }).url).toBe('/p/commits/fix/commit?commit=abc');
    expect(roundtrip('/p', { new_commit_id: 'abc' }).url).toBe('/p/commit/abc?');
  });

  test('"nothing selected" survives the round trip', () => {
    expect(roundtrip('/p/commit/abc', { ref_commit_id: '' }).selected.ref_commit_id).toBe('');
    expect(roundtrip('/p/commit/abc', { new_commit_id: '' }).selected.new_commit_id).toBe('');
  });

  test('lists survive the round trip, including empty ones', () => {
    expect(roundtrip('/p/commit/a', { selected_metrics: ['psnr', 'ssim'] }).selected.selected_metrics).toEqual(['psnr', 'ssim']);
    expect(roundtrip('/p/commit/a', { selected_metrics: ['psnr'] }).selected.selected_metrics).toEqual(['psnr']);
    expect(roundtrip('/p/commit/a', { selected_metrics: [] }).selected.selected_metrics).toEqual([]);
    expect(roundtrip('/p/commit/a', { selected_views: 'logs' }).selected.selected_views).toEqual(['logs']);
  });

  test('numbers and strings', () => {
    const { selected } = roundtrip('/p/commit/a', { sort_order: 1, sort_by: 'psnr', filter_batch_new: 'a b -c' });
    expect(selected.sort_order).toBe(1);
    expect(selected.sort_by).toBe('psnr');
    expect(selected.filter_batch_new).toBe('a b -c');
  });

  test('null removes from the URL, the current project is implicit', () => {
    const { url } = roundtrip('/p/commit/a?filter=x&new_project=q', { filter_batch_new: null, new_project: 'p' });
    expect(url).toBe('/p/commit/a?');
  });

  test('defaults are not in the URL', () => {
    const { url, selected } = roundtrip('/p/commit/a?batch=x&batch_ref=y&filter=f&sort_order=1&search=s', {
      selected_batch_new: 'default', selected_batch_ref: 'default', filter_batch_new: '', search: '', sort_order: undefined,
    });
    expect(url).toBe('/p/commit/a?');
    expect(selected).toMatchObject({ selected_batch_new: 'default', filter_batch_new: '', sort_order: undefined });
    // an order users chose stays, whatever it is
    expect(roundtrip('/p/commit/a', { sort_order: -1 }).url).toBe('/p/commit/a?sort_order=-1');
    // '' still means "no commit selected"
    expect(roundtrip('/p/commit/a', { ref_commit_id: '' }).url).toBe('/p/commit/a?reference=');
  });

  test('callers give the defaults of their options', () => {
    const { pathname, search } = new URL('/p/commit/a?show_all_files=true&selected_metrics=psnr&selected_metrics=ssim', 'http://localhost');
    const defaults = { show_all_files: false, selected_metrics: ['psnr', 'ssim'], relative: true };
    const next = url_for_selection({ show_all_files: false, selected_metrics: ['psnr', 'ssim'], relative: false }, { pathname, search }, defaults);
    expect(next.search).toBe('relative=false');
    const other_metrics = url_for_selection({ selected_metrics: ['ssim'] }, { pathname, search }, defaults);
    expect(other_metrics.search).toBe('show_all_files=true&selected_metrics=ssim');
  });

  test('the legacy batch_new is replaced', () => {
    expect(roundtrip('/p/commit/a?batch_new=x', { selected_batch_new: 'default' }).url).toBe('/p/commit/a?');
    expect(roundtrip('/p/commit/a?batch_new=x', { selected_batch_new: 'y' }).selected.selected_batch_new).toBe('y');
  });

  test('long lists survive the round trip', () => {
    const metrics = [...Array(25).keys()].map(i => `m${i}`);
    expect(roundtrip('/p/commit/a', { selected_metrics: metrics }).selected.selected_metrics).toEqual(metrics);
  });

  test('paths are encoded', () => {
    const { url, selected } = roundtrip('/g/p', { branch: 'fix#12' });
    expect(url.split('?')[0]).toBe('/g/p/commits/fix%2312');
    expect(selected.branch).toBe('fix#12');
    expect(roundtrip('/g/p/commits', { branch: 'feature/x' }).url.split('?')[0]).toBe('/g/p/commits/feature/x');
  });

  test('the project shown is kept when other components change the selection', () => {
    const { url } = roundtrip('/p/commit/a?new_project=q', { selected_views: ['logs'] });
    expect(select(url).new_project).toBe('q');
  });

  test('switching new and reference', () => {
    const before = select('/p/commit/a?reference=b&batch=x&batch_ref=y');
    const { selected } = roundtrip('/p/commit/a?reference=b&batch=x&batch_ref=y', {
      new_commit_id: before.ref_commit_id, ref_commit_id: before.new_commit_id,
      selected_batch_new: before.selected_batch_ref, selected_batch_ref: before.selected_batch_new,
    });
    expect(selected).toMatchObject({ new_commit_id: 'b', ref_commit_id: 'a', selected_batch_new: 'y', selected_batch_ref: 'x' });
  });

  test('branches and committers have their own pages', () => {
    expect(roundtrip('/p/commit/a', { branch: 'feature/x', committer: null }).url.split('?')[0]).toBe('/p/commits/feature/x');
    expect(roundtrip('/p', { branch: null, committer: 'Alice' }).url.split('?')[0]).toBe('/p/committer/Alice');
    // not /p, that may open on the runs
    expect(roundtrip('/p/commits/x', { branch: null, committer: null }).url.split('?')[0]).toBe('/p/commits');
  });

  test('dates are written as days', () => {
    const { url, selected } = roundtrip('/p/commits', { from: new Date(2026, 8, 1, 15), to: new Date(2026, 8, 3) });
    expect(url).toBe('/p/commits?from=2026-09-01&to=2026-09-03');
    expect(selected.date_range[0]).toEqual(new Date(2026, 8, 1));
    expect(selected.date_range[1]).toEqual(new Date(2026, 8, 3, 23, 59, 59, 999));
  });
});


test('the default date range is the last days', () => {
  const [from, to] = date_range_from_query({});
  expect(to > new Date()).toBe(true);
  expect((to - from) / (24 * 3600 * 1000)).toBeCloseTo(4, 0);
  // invalid dates are ignored
  expect(date_range_from_query({ from: 'yesterday' })[0]).toEqual(from);
});

test('dates relative to today, for links that keep showing the latest commits', () => {
  vi.useFakeTimers({ now: new Date(2026, 11, 24, 15) });
  try {
    const from = value => date_range_from_query({ from: value })[0];
    expect(from('30d')).toEqual(new Date(2026, 10, 24));
    expect(from('6w')).toEqual(new Date(2026, 10, 12));
    expect(from('3m')).toEqual(new Date(2026, 8, 24));
    expect(from('1y')).toEqual(new Date(2025, 11, 24));
    // up to today, or another day
    expect(date_range_from_query({ from: '6w' })[1]).toEqual(new Date(2026, 11, 24, 23, 59, 59, 999));
    expect(date_range_from_query({ from: '6w', to: '2w' })[1]).toEqual(new Date(2026, 11, 10, 23, 59, 59, 999));
    // not a range: the default
    expect(from('6 weeks')).toEqual(new Date(2026, 11, 21));
  } finally {
    vi.useRealTimers();
  }
});


describe('several references', () => {
  const ids = selected => selected.references.map(r => r.commit_id);
  // applies an action on the selection of a URL, and reads the selection back
  const act = (url, action, ...args) => roundtrip(url, action(select(url), ...args));

  test('without other references, the reference is the only one', () => {
    const s = select('/p/commit/a?reference=b&batch_ref=x&filter_ref=f');
    expect(s.references).toEqual([{ project: 'p', commit_id: 'b', batch: 'x', filter: 'f', label: '', together: true }]);
    expect(s.ref_index).toBe(0);
    expect(select('/p/commit/a').references).toEqual([{ project: 'p', commit_id: null, batch: 'default', filter: '', label: '', together: true }]);
  });

  test('the reference shown is at ref_index among the others', () => {
    const s = select('/p/commit/a?reference=c&compare=b&compare=d&ref_index=1');
    expect(ids(s)).toEqual(['b', 'c', 'd']);
    expect(s.ref_commit_id).toBe('c');
    // out of range: clamped
    expect(select('/p/commit/a?reference=c&compare=b&ref_index=9').ref_index).toBe(1);
    expect(select('/p/commit/a?reference=c&compare=b&ref_index=x').ref_index).toBe(0);
  });

  test('references with a batch, filter or project', () => {
    const { url, selected } = act('/p/commit/a?reference=b', add_reference, { commit_id: 'c', batch: 'tuning', filter: 'scene:1', project: 'other' });
    expect(selected.references[1]).toEqual({ commit_id: 'c', batch: 'tuning', filter: 'scene:1', project: 'other', label: 'ref 2', together: true });
    // the old reference, now not shown, is only a commit id
    expect(new URLSearchParams(url.split('?')[1]).get('compare')).toBe('b');
    expect(selected).toMatchObject({ ref_commit_id: 'c', selected_batch_ref: 'tuning', filter_batch_ref: 'scene:1', ref_project: 'other', ref_index: 1 });
  });

  test('switching keeps their order', () => {
    const url = '/p/commit/a?reference=b&compare=c&compare=d';
    const { url: next, selected } = act(url, show_reference, 2);
    expect(ids(selected)).toEqual(['b', 'c', 'd']);
    expect(selected.ref_commit_id).toBe('d');
    expect(next).toBe('/p/commit/a?reference=d&compare=b&compare=c&ref_index=2');
    // back to the first: no ref_index in the URL
    expect(act(next, show_reference, 0).url).toBe('/p/commit/a?reference=b&compare=c&compare=d');
  });

  test('adding a reference shows it, adding one we have shows it', () => {
    const { url, selected } = act('/p/commit/a?reference=b', add_reference, { commit_id: 'c' });
    expect(ids(selected)).toEqual(['b', 'c']);
    expect(selected.ref_commit_id).toBe('c');
    const again = act(url, add_reference, { commit_id: 'b' }).selected;
    expect(ids(again)).toEqual(['b', 'c']);
    expect(again.ref_commit_id).toBe('b');
  });

  test('adding a reference can keep the one compared', () => {
    const { url, selected } = act('/p/commit/a?reference=b', add_reference, { commit_id: 'c', batch: 'x' }, { keep: true });
    expect(ids(selected)).toEqual(['b', 'c']);
    expect(selected).toMatchObject({ ref_index: 0, ref_commit_id: 'b', selected_batch_ref: 'default' });
    expect(selected.references[1]).toMatchObject({ batch: 'x', together: true });
    // one we have: nothing changes, but it's shown if it was hidden
    expect(act(url, add_reference, { commit_id: 'c', batch: 'x' }, { keep: true }).url).toBe(url);
    const hidden = act(url, toggle_together, 1);
    expect(hidden.selected.references[1].together).toBe(false);
    expect(act(hidden.url, add_reference, { commit_id: 'c', batch: 'x' }, { keep: true }).url).toBe(url);
    // a copy goes next to its original, whichever is compared
    const after = act('/p/commit/a?reference=b&compare=c&ref_index=1', duplicate_reference, 0, { keep: true }).selected;
    expect(ids(after)).toEqual(['c', 'c', 'b']);
    expect(after).toMatchObject({ ref_index: 2, ref_commit_id: 'b' });
  });

  test('without a reference, the one added takes its place', () => {
    const selected = { ...select('/p/commit/a?reference='), project: 'p' };
    expect(selected.references).toHaveLength(1);
    expect(add_reference(selected, { commit_id: 'c', batch: 'x' }, { keep: true })).toMatchObject({ ref_commit_id: 'c', selected_batch_ref: 'x', other_refs: [], ref_index: 0 });
  });

  test('removing a reference', () => {
    const url = '/p/commit/a?reference=c&compare=b&compare=d&ref_index=1';
    // the one shown: the next one is shown
    expect(act(url, remove_reference, 1).selected).toMatchObject({ ref_commit_id: 'd', ref_index: 1 });
    // the last one shown: the one before
    expect(act('/p/commit/a?reference=d&compare=b&ref_index=1', remove_reference, 1).selected).toMatchObject({ ref_commit_id: 'b', ref_index: 0 });
    // another one: the same is shown
    const before = act(url, remove_reference, 0).selected;
    expect(ids(before)).toEqual(['c', 'd']);
    expect(before).toMatchObject({ ref_commit_id: 'c', ref_index: 0 });
    // the last one can't be removed
    expect(remove_reference(select('/p/commit/a?reference=b'), 0)).toEqual({});
    // without other references, the URL is as before
    expect(act('/p/commit/a?reference=b&compare=c', remove_reference, 1).url).toBe('/p/commit/a?reference=b');
  });

  test('a reference swapped with the top results: both go in the bars, nothing else changes', () => {
    const { url, selected } = act('/p/commit/a?batch=x&reference=b&compare=c', swap_with_top, 1);
    expect(selected.new_commit_id).toBe('c');
    expect(selected.selected_batch_new).toBe('default');
    // the place keeps its name: "ref 2" is now the commit that was on top, and the top is "new". Colors follow results.
    expect(selected.references).toEqual([
      { project: 'p', commit_id: 'b', batch: 'default', filter: '', label: '', color: 1, together: true },
      { project: 'p', commit_id: 'a', batch: 'x', filter: '', label: 'ref 2', color: 0, together: true },
    ]);
    // the old top results are in the bottom bar
    expect(selected).toMatchObject({ ref_commit_id: 'a', ref_index: 1, selected_batch_ref: 'x', label_new: '' });
    expect(url).toBe("/p/commit/c?reference=a&compare%5B0%5D%5Bcommit%5D=b&compare%5B0%5D%5Bcolor%5D=1&batch_ref=x&label_ref=ref%202&color_ref=0&ref_index=1");
    // swapping again goes back, with the reference compared shown
    expect(act(url, swap_with_top, 1).selected).toMatchObject({
      new_commit_id: 'a', selected_batch_new: 'x', ref_commit_id: 'c', ref_index: 1, label_ref: 'ref 2', label_new: '',
    });
  });

  describe('references shown together', () => {
    // which references are ticked, by commit, and the primary
    const ticked = selected => selected.references.filter(r => r.together).map(r => r.commit_id);
    const primary = selected => selected.references[selected.ref_index].commit_id;
    const url = '/p/commit/a?reference=b&compare=c&compare=d';
    // users don't want to see d
    const unticked = act(url, toggle_together, 2);

    test('they are all ticked by default, URLs are as before', () => {
      expect(ticked(select(url))).toEqual(['b', 'c', 'd']);
      expect(select(url).together_mode).toBe(null);
      expect(act(unticked.url, toggle_together, 2).url).toBe(url);
      expect(act(url, show_reference, 1).url).toBe('/p/commit/a?reference=c&compare=b&compare=d&ref_index=1');
    });

    test('those users untick are in the URL, on their reference', () => {
      expect(unticked.url).toBe('/p/commit/a?reference=b&compare%5B0%5D=c&compare%5B1%5D%5Bcommit%5D=d&compare%5B1%5D%5Btogether%5D=0');
      expect(unticked.selected.references.map(r => r.together)).toEqual([true, true, false]);
      // links written by hand, and from before they were ticked by default
      expect(ticked(select('/p/commit/a?reference=b&compare[0][commit]=c&compare[0][together]=false'))).toEqual(['b']);
      expect(ticked(select('/p/commit/a?reference=b&compare[0][commit]=c&compare[0][together]=1'))).toEqual(['b', 'c']);
      expect(ticked(select('/p/commit/a?reference=b&compare[0][commit]=c&compare[0][together]=true'))).toEqual(['b', 'c']);
    });

    test('together or one at a time: the link says it', () => {
      expect(select(`${url}&together=0`).together_mode).toBe('one');
      expect(select(`${url}&together=1`).together_mode).toBe('all');
      expect(select(`${url}&together=x`).together_mode).toBe(null);
      const one = act(url, set_together_mode, 'one');
      expect(one.url).toBe(`${url}&together=0`);
      expect(one.selected.together_mode).toBe('one');
      const all = act(one.url, set_together_mode, 'all');
      expect(all.url).toBe(`${url}&together=1`);
      // the ticks stay, whatever the mode
      expect(ticked(act(unticked.url, set_together_mode, 'one').selected)).toEqual(['b', 'c']);
      expect(ticked(act(unticked.url, set_together_mode, 'all').selected)).toEqual(['b', 'c']);
      // together with none ticked would show nothing more: they all are again
      const none = act(unticked.url, toggle_together, 1);
      expect(ticked(none.selected)).toEqual(['b']);
      expect(ticked(act(none.url, set_together_mode, 'one').selected)).toEqual(['b']);
      expect(act(none.url, set_together_mode, 'all').url).toBe(`${url}&together=1`);
      // no mode: what users last chose
      expect(roundtrip(one.url, { together_mode: null }).url).toBe(url);
      // other changes keep it
      expect(act(one.url, show_reference, 1).selected.together_mode).toBe('one');
    });

    test('the base is the reference compared, or the new results: the link says which', () => {
      expect(select(url).base).toBe('reference');
      expect(select(`${url}&base=x`).base).toBe('reference');
      // older links: the reference was the images' base with ?anchor=reference, the new results without it
      expect(select(`${url}&anchor=reference`).base).toBe('reference');
      expect(set_base(select(url), 'new')).toEqual({ base: 'new' });
      const on_new = act(url, set_base, 'new');
      expect(on_new.url).toBe(`${url}&base=new`);
      expect(on_new.selected.base).toBe('new');
      // a reference as the base: it's the one compared
      const on_reference = act(on_new.url, set_base, 2);
      expect(on_reference.url).toBe('/p/commit/a?reference=d&compare=b&compare=c&ref_index=2');
      expect(on_reference.selected).toMatchObject({ base: 'reference', ref_commit_id: 'd' });
      // a hidden reference picked as the base is shown, and what was the base stays shown: nothing disappears
      const hidden = act(url, toggle_together, 2);
      expect(ticked(act(hidden.url, set_base, 2).selected)).toEqual(['b', 'c', 'd']);
      // ...unlike r, that keeps as many shown
      expect(ticked(act(hidden.url, show_reference, 2).selected)).toEqual(['c', 'd']);
      // the older name goes away from links that say it
      expect(act(`${url}&anchor=reference`, set_base, 'new').url).toBe(`${url}&base=new`);
      // another reference compared, or the rows swapped: new stays the base
      expect(act(on_new.url, show_reference, 1).selected).toMatchObject({ base: 'new', ref_commit_id: 'c' });
      expect(roundtrip(on_new.url, switch_new_and_reference(select(on_new.url))).selected.base).toBe('new');
      expect(act(on_new.url, add_reference, { commit_id: 'e' }).selected.base).toBe('new');
      expect(act(on_new.url, set_together_mode, 'one').selected.base).toBe('new');
    });

    test('the reference compared can be hidden when new is the base: the next one shown takes its place', () => {
      // the base: always shown
      expect(toggle_together(select(url), 0)).toEqual({});
      const on_new = act(url, set_base, 'new');
      const hidden = act(on_new.url, toggle_together, 0);
      expect(hidden.selected).toMatchObject({ base: 'new', ref_index: 1, ref_commit_id: 'c' });
      expect(ticked(hidden.selected)).toEqual(['c', 'd']);
      // the references keep their order, and showing it again keeps the new one compared
      expect(hidden.selected.references.map(r => r.commit_id)).toEqual(['b', 'c', 'd']);
      const again = act(hidden.url, toggle_together, 0);
      expect(ticked(again.selected)).toEqual(['b', 'c', 'd']);
      expect(primary(again.selected)).toBe('c');
      // the last one: the one before it takes its place
      const last = act(act(url, set_base, 2).url, set_base, 'new');
      expect(primary(act(last.url, toggle_together, 2).selected)).toBe('c');
      // the last reference shown stays shown
      const alone = act(act(hidden.url, toggle_together, 2).url, toggle_together, 1);
      expect(ticked(alone.selected)).toEqual(['c']);
      expect(toggle_together(alone.selected, 1)).toEqual({});
    });

    test('the primary is always shown', () => {
      expect(toggle_together(select(url), 0)).toEqual({});
      expect(toggle_together(select(url), 9)).toEqual({});
      expect(select(unticked.url).references[0].together).toBe(true);
    });

    test('another primary takes the place of the one it replaces: as many are shown', () => {
      // a reference that wasn't shown: the primary it replaces isn't anymore
      const { selected, url: next } = act(unticked.url, show_reference, 2);
      expect(primary(selected)).toBe('d');
      expect(ticked(selected)).toEqual(['c', 'd']);
      // a ticked reference as primary: the same are shown
      const swapped = act(unticked.url, show_reference, 1).selected;
      expect(primary(swapped)).toBe('c');
      expect(ticked(swapped)).toEqual(['b', 'c']);
      // and back
      expect(act(next, show_reference, 0).url).toBe(unticked.url);
    });

    test('a reference added is ticked, like the others', () => {
      const { selected } = act(unticked.url, add_reference, { commit_id: 'e' });
      expect(primary(selected)).toBe('e');
      expect(ticked(selected)).toEqual(['b', 'c', 'e']);
      expect(act(url, add_reference, { commit_id: 'e' }).url).toBe('/p/commit/a?reference=e&compare=b&compare=c&compare=d&label_ref=ref%204&ref_index=3');
      // one we have already
      expect(ticked(act(unticked.url, add_reference, { commit_id: 'c' }).selected)).toEqual(['b', 'c']);
    });

    test('ticks follow their references', () => {
      // moved
      const moved = act(unticked.url, move_reference, 2, 0).selected;
      expect(ids(moved)).toEqual(['d', 'b', 'c']);
      expect(ticked(moved)).toEqual(['b', 'c']);
      expect(primary(moved)).toBe('b');
      // renamed
      const renamed = act(unticked.url, rename_reference, 2, 'night').selected;
      expect(renamed.references[2]).toMatchObject({ label: 'night', together: false });
      expect(ticked(act(unticked.url, rename_reference, 1, 'night').selected)).toEqual(['b', 'c']);
      // removed: another one, the unticked one, the primary
      expect(ticked(act(unticked.url, remove_reference, 1).selected)).toEqual(['b']);
      expect(act(unticked.url, remove_reference, 2).url).not.toContain('together');
      const removed = act(unticked.url, remove_reference, 0).selected;
      expect(primary(removed)).toBe('c');
      expect(ticked(removed)).toEqual(['c']);
      // duplicated: the copy is the primary
      const copied = act(unticked.url, duplicate_reference, 2).selected;
      expect(ids(copied)).toEqual(['b', 'c', 'd', 'd']);
      expect(copied.ref_index).toBe(3);
      expect(copied.references.map(r => r.together)).toEqual([true, true, false, true]);
    });

    test('ticks stay when the bars are swapped', () => {
      // the primary and the top results
      const switched = roundtrip(unticked.url, switch_new_and_reference(select(unticked.url))).selected;
      expect(switched).toMatchObject({ new_commit_id: 'b', ref_commit_id: 'a' });
      expect(ticked(switched)).toEqual(['a', 'c']);
      expect(ticked(act(unticked.url, swap_with_top, 0).selected)).toEqual(['a', 'c']);
      // another reference goes on top: the top results take its place
      const other = act(unticked.url, swap_with_top, 1).selected;
      expect(other).toMatchObject({ new_commit_id: 'c', ref_commit_id: 'a', ref_index: 1 });
      expect(ticked(other)).toEqual(['b', 'a']);
    });

    test('ticks come with batches, filters, names and colors', () => {
      const start = '/p/commit/a?reference=b&compare[0][commit]=c&compare[0][batch]=x&compare[0][filter]=f&compare[0][label]=night&compare[0][color]=4&compare[0][together]=0';
      const { selected } = act(start, show_reference, 1);
      expect(selected).toMatchObject({ ref_commit_id: 'c', selected_batch_ref: 'x', filter_batch_ref: 'f', label_ref: 'night', color_ref: 4 });
      expect(ticked(selected)).toEqual(['c']);
      expect(act(start, toggle_together, 1).selected.references[1]).toMatchObject({ batch: 'x', filter: 'f', label: 'night', color: 4, together: true });
    });

    test("references from the page say in `ticked` what users ticked: `together` is what's shown", () => {
      // one at a time: none is shown together, the ticks stay
      const selected = select(url);
      const shown = { ...selected, references: selected.references.map((r, i) => ({ ...r, ticked: i !== 2, together: true })) };
      expect(roundtrip(url, show_reference(shown, 1)).url).toBe('/p/commit/a?reference=c&compare%5B0%5D=b&compare%5B1%5D%5Bcommit%5D=d&compare%5B1%5D%5Btogether%5D=0&ref_index=1');
      expect(ticked(roundtrip(url, toggle_together(shown, 2)).selected)).toEqual(['b', 'c', 'd']);
      expect(ticked(roundtrip(url, move_reference(shown, 2, 0)).selected)).toEqual(['b', 'c']);
    });
  });

  test('changing the reference shown keeps the others', () => {
    const { selected } = roundtrip('/p/commit/a?reference=b&compare=c', { ref_commit_id: 'z' });
    expect(ids(selected)).toEqual(['z', 'c']);
  });

  test('reordering keeps the reference shown', () => {
    const url = '/p/commit/a?reference=b&compare=c&compare=d';
    const { selected } = act(url, move_reference, 0, 2);
    expect(ids(selected)).toEqual(['c', 'd', 'b']);
    expect(selected).toMatchObject({ ref_commit_id: 'b', ref_index: 2 });
    // they keep their names: "ref" isn't first anymore, the others are written down
    expect(reference_names(selected.references)).toEqual(['ref 2', 'ref 3', 'ref']);
    expect(ids(act(url, move_reference, 2, 1).selected)).toEqual(['b', 'd', 'c']);
    // out of the list: nothing changes
    expect(move_reference(select(url), 0, -1)).toEqual({});
  });

  test("a reference's batch and filter change wherever it is, the one compared stays", () => {
    const { selected } = act('/p/commit/a?reference=b&compare=c&compare=d', update_reference, 2, { batch: 'nightly', filter: 'night' });
    expect(selected.references.map(r => [r.commit_id, r.batch, r.filter])).toEqual([['b', 'default', ''], ['c', 'default', ''], ['d', 'nightly', 'night']]);
    expect(selected.ref_index).toBe(0);
  });

  test('a reference already compared is shown, a copy of it is added', () => {
    const url = '/p/commit/a?reference=b&compare=c';
    expect(act(url, add_reference, { commit_id: 'c' }).selected.references).toHaveLength(2);
    const { selected } = act(url, add_reference, { commit_id: 'c' }, { copy: true });
    expect(ids(selected)).toEqual(['b', 'c', 'c']);
    expect(selected.ref_index).toBe(2);
  });

  test('a duplicate is shown, next to the original, to change its batch or filter', () => {
    const { url, selected } = act('/p/commit/a?reference=b&batch_ref=x&label_ref=v1&compare=c', duplicate_reference, 0);
    expect(ids(selected)).toEqual(['b', 'b', 'c']);
    expect(selected).toMatchObject({ ref_index: 1, selected_batch_ref: 'x', label_ref: 'v1 copy' });
    // the others keep their names
    expect(reference_names(selected.references)).toEqual(['v1', 'v1 copy', 'ref']);
    // then users change its batch: the original keeps its own
    const changed = roundtrip(url, { selected_batch_ref: 'y' }).selected;
    expect(changed.references.map(r => r.batch)).toEqual(['x', 'y', 'default']);
    expect(changed.references[0].label).toBe('v1');
  });

  test('references are called "ref", then "ref 2", "ref 3"... and keep their names', () => {
    // the first one keeps "ref" when users stack more
    let { url, selected } = act('/p/commit/a?reference=b', add_reference, { commit_id: 'c' });
    expect(reference_names(selected.references)).toEqual(['ref', 'ref 2']);
    ({ url, selected } = act(url, add_reference, { commit_id: 'd' }));
    expect(reference_names(selected.references)).toEqual(['ref', 'ref 2', 'ref 3']);
    // removing one doesn't rename the others, the next one added gets the free name
    ({ url, selected } = act(url, remove_reference, 1));
    expect(reference_names(selected.references)).toEqual(['ref', 'ref 3']);
    ({ url, selected } = act(url, add_reference, { commit_id: 'e' }));
    expect(reference_names(selected.references)).toEqual(['ref', 'ref 3', 'ref 2']);
    // dragging doesn't either
    ({ url, selected } = act(url, move_reference, 2, 0));
    expect(reference_names(selected.references)).toEqual(['ref 2', 'ref', 'ref 3']);
    expect(selected.ref_commit_id).toBe('e');
    // a copy of one of them is the next "ref N"
    ({ url, selected } = act(url, duplicate_reference, 1));
    expect(reference_names(selected.references)).toEqual(['ref 2', 'ref', 'ref 4', 'ref 3']);
    // links from before: the first is "ref", the others the next free names
    expect(reference_names(select('/p/commit/a?reference=b&compare=c&compare=d').references)).toEqual(['ref', 'ref 2', 'ref 3']);
    expect(reference_names(select('/p/commit/a?reference=b&label_ref=ref%202&compare=c').references)).toEqual(['ref 2', 'ref']);
  });

  test('copies of references people named are "<name> copy"', () => {
    const url = '/p/commit/a?reference=b&label_ref=night&compare=c';
    const { url: next, selected } = act(url, duplicate_reference, 0);
    expect(reference_names(selected.references)).toEqual(['night', 'night copy', 'ref']);
    expect(reference_names(act(next, duplicate_reference, 0).selected.references)).toEqual(['night', 'night copy 2', 'night copy', 'ref']);
    // without a name, a copy only has its place's
    expect(reference_names(act('/p/commit/a?reference=b', duplicate_reference, 0).selected.references)).toEqual(['ref', 'ref 2']);
  });

  test('swapping new and a reference: names users gave follow their results', () => {
    // our names stay in place
    let s = select('/p/commit/a?reference=b&compare=c');
    expect(switch_new_and_reference(s)).toMatchObject({ new_commit_id: 'b', ref_commit_id: 'a', label_new: '', label_ref: '' });
    // users' names follow their results
    s = select('/p/commit/a?label=ISP%20v2&reference=b&label_ref=ISP%20v1');
    expect(switch_new_and_reference(s)).toMatchObject({ label_new: 'ISP v1', label_ref: 'ISP v2' });
    // a named reference becomes new: its place gets a name of ours
    s = select('/p/commit/a?reference=b&label_ref=night&compare=c');
    expect(switch_new_and_reference(s)).toMatchObject({ label_new: 'night', label_ref: 'ref 2' });
    expect(act('/p/commit/a?label=ISP%20v2&reference=b&compare=c', swap_with_top, 1).selected).toMatchObject({ label_new: '', references: [{ label: '' }, { label: 'ISP v2' }] });
  });

  test('other changes keep references with names or batches', () => {
    const url = '/p/commit/a?reference=b&compare%5B0%5D=c&compare%5B1%5D%5Bcommit%5D=d&compare%5B1%5D%5Blabel%5D=ref%203';
    const before = select(url).references;
    expect(before.map(r => r.commit_id)).toEqual(['b', 'c', 'd']);
    const { selected } = roundtrip(url, { filter_batch_ref: 'scene', label_ref: 'night' });
    expect(selected.references).toEqual([{ ...before[0], filter: 'scene', label: 'night' }, before[1], before[2]]);
  });

  test('users name what they compare, the names are in the URL', () => {
    const s = select('/p/commit/a?label=ISP%20v2&reference=b&label_ref=ISP%20v1');
    expect(s).toMatchObject({ label_new: 'ISP v2', label_ref: 'ISP v1' });
    expect(s.references[0].label).toBe('ISP v1');
    // the others' names go with them
    const { url, selected } = act('/p/commit/a?reference=b&compare=c', rename_reference, 1, 'night');
    expect(selected.references[1].label).toBe('night');
    expect(url).toBe('/p/commit/a?reference=b&compare%5B0%5D%5Bcommit%5D=c&compare%5B0%5D%5Blabel%5D=night');
    // and follow them when they are shown, or shown as new
    expect(act(url, show_reference, 1).selected).toMatchObject({ ref_commit_id: 'c', label_ref: 'night' });
    expect(act(url, swap_with_top, 1).selected).toMatchObject({ new_commit_id: 'c', label_new: 'night' });
    // no name: as before
    expect(roundtrip('/p/commit/a?label=x', { label_new: '' }).url).toBe('/p/commit/a?');
  });

  test('references keep their colors wherever they go, freed colors are used again', () => {
    const colors = selected => reference_colors(selected.references);
    // links from before, and while users only add references: colors in order, nothing more in the URL
    expect(colors(select('/p/commit/a?reference=b&compare=c&compare=d'))).toEqual([1, 2, 3]);
    let { url, selected } = act('/p/commit/a?reference=b', add_reference, { commit_id: 'c' });
    ({ url, selected } = act(url, add_reference, { commit_id: 'd' }));
    expect(colors(selected)).toEqual([1, 2, 3]);
    expect(url).not.toMatch(/color/);
    // dragging: they keep their colors
    ({ url, selected } = act(url, move_reference, 2, 0));
    expect(ids(selected)).toEqual(['d', 'b', 'c']);
    expect(colors(selected)).toEqual([3, 1, 2]);
    // switching: too
    ({ url, selected } = act(url, show_reference, 1));
    expect(colors(selected)).toEqual([3, 1, 2]);
    expect(selected.color_ref).toBe(1);
    // removing one: the others keep theirs, the next one added gets the free color
    ({ url, selected } = act(url, remove_reference, 1));
    expect(colors(selected)).toEqual([3, 2]);
    ({ url, selected } = act(url, add_reference, { commit_id: 'e' }));
    expect(colors(selected)).toEqual([3, 2, 1]);
    // a copy gets the next free color
    ({ url, selected } = act(url, duplicate_reference, 0));
    expect(ids(selected)).toEqual(['d', 'd', 'c', 'e']);
    expect(colors(selected)).toEqual([3, 4, 2, 1]);
    // renaming keeps it
    expect(colors(act(url, rename_reference, 2, 'night').selected)).toEqual([3, 4, 2, 1]);
    // swapping with the top results: colors follow their results
    const swapped = act(url, swap_with_top, 2).selected;
    expect(side_colors(swapped.color_new, swapped.references)).toEqual([2, 3, 4, 0, 1]);
    // and back
    const back = act(act(url, swap_with_top, 2).url, swap_with_top, 2).selected;
    expect(side_colors(back.color_new, back.references)).toEqual([0, 3, 4, 2, 1]);
  });

  test('the new results and the reference swapped: their colors follow them, changing a commit keeps its color', () => {
    let { url, selected } = act('/p/commit/a?reference=b&compare=c', switch_new_and_reference);
    expect(selected).toMatchObject({ new_commit_id: 'b', ref_commit_id: 'a', color_ref: 0 });
    expect(side_colors(selected.color_new, selected.references)).toEqual([1, 0, 2]);
    // another commit on top: the same color
    ({ url, selected } = roundtrip(url, { new_commit_id: 'd' }));
    expect(side_colors(selected.color_new, selected.references)).toEqual([1, 0, 2]);
    // swapped back: as before, nothing in the URL
    expect(act(url, switch_new_and_reference).url).not.toMatch(/color/);
  });

  test('past 6 references they are gray, until a color is freed', () => {
    let { url, selected } = { url: '/p/commit/a?reference=b&compare=c&compare=d&compare=e&compare=f&compare=g&compare=h' };
    expect(reference_colors(select(url).references)).toEqual([1, 2, 3, 4, 5, 6, undefined]);
    ({ url, selected } = act(url, remove_reference, 1));
    expect(reference_colors(selected.references)).toEqual([1, 3, 4, 5, 6, 2]);
    // colors in the URL that don't exist, or that another has already, are ignored
    expect(reference_colors(select('/p/commit/a?reference=b&color_ref=9&compare%5B0%5D%5Bcommit%5D=c&compare%5B0%5D%5Bcolor%5D=1').references)).toEqual([2, 1]);
    expect(reference_colors(select('/p/commit/a?reference=b&color_ref=2&compare%5B0%5D%5Bcommit%5D=c&compare%5B0%5D%5Bcolor%5D=2').references)).toEqual([2, 1]);
  });
});


describe('project_url', () => {
  it("is the project's path, or its commits when the app has a page with the same name", () => {
    expect(project_url('group/repo')).toBe('/group/repo');
    expect(project_url('a b/c')).toBe('/a%20b/c');
    expect(project_url('projects')).toBe('/projects/commits');
    expect(project_url('settings')).toBe('/settings/commits');
    // only exact matches are the app's
    expect(project_url('projects/sub')).toBe('/projects/sub');
  });
});


describe('usage analytics', () => {
  test('choosing a reference commit is a comparison, writing its full id back is not', () => {
    track.mockClear();
    history.replace('/group/repo/commit/abc');
    updateSelected({ ref_commit_id: 'def' });
    expect(track).toHaveBeenCalledWith('commit_compare', {}, { project_id: 'group/repo' });
    // the page resolves "def" to its full id, quietly
    updateSelected({ ref_commit_id: 'def0123' }, { replace: true });
    // the same reference again, or a batch: nothing
    updateSelected({ ref_commit_id: 'def0123', selected_batch_ref: 'tuning' });
    updateSelected({ ref_commit_id: '' });
    expect(track).toHaveBeenCalledTimes(1);
  });
});

describe('dates typed in the date pickers', () => {
  const day = date => date && [date.getFullYear(), date.getMonth() + 1, date.getDate(), date.getHours()];

  it('reads them as toLocaleDateString() writes them, whatever the locale', () => {
    for (const locale of ['en-US', 'en-GB', 'de-DE', 'fr-FR', 'ja-JP', 'he-IL']) {
      const date = new Date(2026, 8, 6);
      expect(day(parse_local_date(date.toLocaleDateString(locale), locale))).toEqual([2026, 9, 6, 0]);
    }
    // the US order, the day before the month elsewhere
    expect(day(parse_local_date('06/09/2026', 'en-US'))).toEqual([2026, 6, 9, 0]);
    expect(day(parse_local_date('06/09/2026', 'en-GB'))).toEqual([2026, 9, 6, 0]);
  });

  it('writes them with the month\'s name, in the locale, and reads them back', () => {
    const date = new Date(2026, 11, 5);
    expect(format_local_date(date, 'en-US')).toBe('Dec 5, 2026');
    expect(format_local_date(null)).toBe('');
    for (const locale of ['en-US', 'en-GB', 'de-DE', 'fr-FR', 'ja-JP', 'he-IL', 'es-ES', 'ru-RU']) {
      for (const month of [0, 5, 6, 8, 11]) {
        const date = new Date(2026, month, 5);
        expect(day(parse_local_date(format_local_date(date, locale), locale))).toEqual([2026, month + 1, 5, 0]);
      }
    }
    // the long name too
    expect(day(parse_local_date('September 17, 2026', 'en-US'))).toEqual([2026, 9, 17, 0]);
    expect(parse_local_date('Blursday 17, 2026', 'en-US')).toBeNull();
  });

  it('reads YYYY-MM-DD as local midnight, and nothing else', () => {
    expect(day(parse_local_date('2026-09-17'))).toEqual([2026, 9, 17, 0]);
    expect(parse_local_date('31/02/2026', 'en-GB')).toBeNull();
    expect(parse_local_date('yesterday')).toBeNull();
    expect(parse_local_date('')).toBeNull();
  });
});

describe('latest_selection', () => {
  const at = search => selection_from_url({ path: route_paths.commit, params: { project_id: 'p', name: 'abc' } }, search);
  it("gives the default reference the id the page found, not to another project's", () => {
    history.replace('/p/commit/abc?batch=nightly');
    const rendered = resolved_selection({ selected: at(''), new_commit: { id: 'abc' }, references: [{ ...at('').references[0], commit_id: 'main1' }] });
    expect(latest_selection(rendered).references.map(side => side.commit_id)).toEqual(['main1']);
    // the page doesn't show the second one yet: it's the latest of project q
    history.replace('/p/commit/abc?compare[0][project]=q&compare[0][batch]=nightly');
    expect(latest_selection(rendered).references.map(side => [side.project, side.commit_id])).toEqual([['p', 'main1'], ['q', null]]);
  });
});
