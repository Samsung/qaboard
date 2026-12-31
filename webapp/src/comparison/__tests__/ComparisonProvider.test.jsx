// The comparison is what project pages show: the commits we compare and their batches, from the URL and the API
import { useEffect } from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider, useComparison, usePage } from '../useComparison';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { routes } from '../../routing/routes';
import { makeQueryClient } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';

const commit = (id, outputs = {}) => ({
  id, branch: 'master', message: `Commit ${id}`, authored_datetime: '2026-09-01T10:00:00Z',
  batches: { default: { id: 1, label: 'default', data: {}, outputs } },
});

const api = {
  '/api/v1/project': { git: {}, qatools_config: { project: { reference_branch: 'master' } } },
  '/api/v1/commit/abc': commit('abcdef123', { 1: { id: 1, test_input_path: 'a', test_input_database: '/', configurations: [], metrics: { psnr: 1 } } }),
  '/api/v1/commit/': commit('fff000'),
  '/api/v1/commit/fff000': commit('fff000', { 5: { id: 5, test_input_path: 'a', test_input_database: '/', configurations: [], metrics: { psnr: 2 } } }),
  '/api/v1/commit/ccc111': commit('ccc111', {
    7: { id: 7, test_input_path: 'a', test_input_database: '/', configurations: [], metrics: { psnr: 3 } },
    8: { id: 8, test_input_path: 'b', test_input_database: '/', configurations: [], metrics: { psnr: 4 } },
  }),
  '/api/v1/commit/ddd222': commit('ddd222'),
};

// what the page last rendered with
let comparison;
const Shown = () => {
  const shown = useComparison();
  useEffect(() => { comparison = shown; });
  const { new_commit, ref_commit, new_batch } = shown;
  return <div>
    <span data-testid="new">{new_commit?.id}{new_commit?.is_loaded ? ' loaded' : ''}</span>
    <span data-testid="ref">{ref_commit?.id}</span>
    <span data-testid="outputs">{new_batch.filtered.outputs.length}</span>
  </div>;
};

const Page = ({ children = <Shown/> }) => {
  const { pathname } = useLocation();
  const { match } = matchRoutes(routes, pathname);
  return <RouteMatch match={match}><ComparisonProvider>{children}</ComparisonProvider></RouteMatch>;
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async url => {
    const { pathname } = new URL(url, 'http://localhost');
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return new Response(JSON.stringify(api[key] ?? {}));
  }));
});
afterEach(() => vi.unstubAllGlobals());

const renders = { page: 0, card: 0 };
const Part = () => { const shown = useComparison(); useEffect(() => { renders.page += 1; comparison = shown; }); return null; };
const Card = () => { usePage(); useEffect(() => { renders.card += 1; }); return null; };
// Pages show hundreds of run cards. If this fails: something the comparison depends on is a new object each time
test('what renders again: the page for its options, its cards only for what they show, nothing for the current run', async () => {
  const rendered = async change => {
    Object.assign(renders, { page: 0, card: 0 });
    await act(change);
    return { ...renders };
  };
  const children = <><Part/><Card/></>;
  const url = '/group/repo/commit/ccc111?reference=fff000';
  act(() => history.replace(url));
  const client = makeQueryClient();
  render(<QueryClientProvider client={client}><HistoryRouter history={history}><Page>{children}</Page></HistoryRouter></QueryClientProvider>);
  await waitFor(() => expect(comparison.new_batch.filtered.outputs).toHaveLength(2));
  await waitFor(() => expect(comparison.ref_batch.outputs).toHaveProperty('5'));
  await act(() => new Promise(resolve => setTimeout(resolve, 0)));

  expect(await rendered(() => history.replace(`${url}&run=7`))).toEqual({ page: 0, card: 0 });
  // the layers over the images, that the link people opened has: each viewer reads them (viewers/images/layerChoices.js)
  expect(await rendered(() => history.replace(`${url}&run=7&layers=-logged-ref`))).toEqual({ page: 0, card: 0 });
  const filtered = await rendered(() => history.replace(`${url}&run=7&filter=b`));
  expect(comparison.new_batch.filtered.outputs).toHaveLength(1);
  expect(filtered.page).toBeGreaterThan(0);
  expect(filtered.card).toBe(0);
  await rendered(() => history.replace(url));

  // a refresh where one run changed: the other runs and the reference are the same objects
  const { 7: a, 8: b } = comparison.new_batch.outputs;
  const changed = structuredClone(api['/api/v1/commit/ccc111']);
  changed.batches.default.outputs[8].metrics.psnr = 5;
  const fetch_all = fetch.getMockImplementation();
  fetch.mockImplementation(async url => new URL(url, 'http://localhost').pathname.startsWith('/api/v1/commit/ccc111') ? new Response(JSON.stringify(changed)) : fetch_all(url));
  await rendered(() => client.invalidateQueries({ queryKey: ['commit'] }));
  await waitFor(() => expect(comparison.new_batch.outputs[8].metrics.psnr).toBe(5));
  expect(renders.card).toBe(0);
  expect(comparison.new_batch.outputs[7]).toBe(a);
  expect(comparison.new_batch.outputs[8]).not.toBe(b);
});

test('while a batch runs its runs hold still, until people ask for the new order', async () => {
  const run = (id, input, rest) => ({ id, test_input_path: input, test_input_database: '/', configurations: [], metrics: {}, ...rest });
  const local = {
    '/api/v1/commit/abcdef': commit('abcdef', { 1: run(1, 'a', { metrics: { psnr: 1 } }), 2: run(2, 'b', { is_pending: true, is_running: true }) }),
    '/api/v1/commit/fff000': commit('fff000', { 5: run(5, 'a', { metrics: { psnr: 1 } }), 6: run(6, 'b', { metrics: { psnr: 1 } }) }),
  };
  const fetch_all = fetch.getMockImplementation();
  fetch.mockImplementation(async url => {
    const { pathname } = new URL(url, 'http://localhost');
    const key = Object.keys(local).find(k => pathname.startsWith(k));
    return key ? new Response(JSON.stringify(local[key])) : fetch_all(url);
  });
  act(() => history.replace('/group/repo/commit/abcdef?reference=fff000'));
  const client = makeQueryClient();
  render(<QueryClientProvider client={client}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
  // the running run is before those where nothing changed
  await waitFor(() => expect(comparison.grouping.sections?.map(s => [s.kind, s.ids])).toEqual([['pending', ['2']], ['same', ['1']]]));
  expect(comparison.moved).toBe(0);
  // it finishes, worse than its reference run
  local['/api/v1/commit/abcdef'].batches.default.outputs[2] = run(2, 'b', { is_failed: true });
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(comparison.moved).toBe(1));
  expect(comparison.attention['2'].kind).toBe('failed');
  expect(comparison.grouping.sections.map(s => s.kind)).toEqual(['pending', 'same']);
  act(() => comparison.reorder());
  expect(comparison.grouping.sections.map(s => s.kind)).toEqual(['failed', 'same']);
  expect(comparison.moved).toBe(0);
});

test('a commit opened by its short id gets its full id in the URL, without fetching it again', async () => {
  act(() => history.replace('/group/repo/commit/abc'));
  render(<QueryClientProvider client={makeQueryClient()}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
  await waitFor(() => expect(window.location.pathname).toBe('/group/repo/commit/abcdef123'));
  expect(screen.getByTestId('new')).toHaveTextContent('abcdef123 loaded');
  expect(screen.getByTestId('outputs')).toHaveTextContent('1');
  // without ?reference=, the reference is the latest commit on the reference branch
  await waitFor(() => expect(new URLSearchParams(window.location.search).get('reference')).toBe('fff000'));
  const commit_requests = fetch.mock.calls.map(([url]) => new URL(url, 'http://localhost').pathname).filter(p => p.startsWith('/api/v1/commit/'));
  expect(commit_requests.sort()).toEqual(['/api/v1/commit/', '/api/v1/commit/abc']);
});

describe('references shown together with the one compared', () => {
  const open = search => {
    act(() => history.replace(`/group/repo/commit/abcdef123?reference=fff000&${search}`));
    render(<QueryClientProvider client={makeQueryClient()}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
  };
  const requests = () => fetch.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.startsWith('/api/v1/commit/'));

  test('by default they all are: they come with their runs, and find the run that matches a new run', async () => {
    open('compare[0]=ccc111&compare[1][commit]=ddd222&compare[1][together]=0');
    expect(comparison.together_mode).toBe('all');
    // there at once, before their runs. Their name comes with their commit (comparison/names.js)
    expect(comparison.together).toMatchObject([{ id: 'group/repo/ccc111/default/', key: 'reference-2', index: 1, number: 2, label: 'ref 2', project: 'group/repo', loading: true }]);
    expect(comparison.together[0].match(comparison.new_batch.outputs[1])).toBeUndefined();
    await waitFor(() => expect(comparison.together[0].loading).toBe(false));
    await waitFor(() => expect(comparison.new_batch.outputs[1]?.reference_id).toBe(5));
    const [entry] = comparison.together;
    expect(entry.commit.id).toBe('ccc111');
    expect(entry.label).toBe('master · ccc111');
    expect(entry.color).toBe(comparison.references[1].color);
    expect(Object.keys(entry.batch.outputs)).toEqual(['7', '8']);
    // the same input, like the reference compared
    const output_new = comparison.new_batch.outputs[1];
    expect(entry.match(output_new)).toBe(entry.batch.outputs[7]);
    expect(entry.match(output_new)).toBe(entry.match(output_new));
    expect(entry.match({ id: 99, test_input_path: 'z', configurations: [] })).toBeUndefined();
    expect(entry.match(undefined)).toBeUndefined();
    // the one compared is not shown together with itself, the one unticked isn't shown
    expect(comparison.references.map(r => [r.id, r.ticked, r.together])).toEqual([
      ['group/repo/fff000/default/', true, false], ['group/repo/ccc111/default/', true, true], ['group/repo/ddd222/default/', false, false],
    ]);
    expect(comparison.compared.map(side => side.key)).toEqual(['new', 'reference']);
    // only those shown are fetched with their runs
    const with_outputs = id => requests().filter(url => url.pathname === `/api/v1/commit/${id}`).map(url => url.searchParams.get('with_outputs'));
    expect(with_outputs('ccc111')).toEqual([null]);
    expect(with_outputs('ddd222')).toEqual(['false']);
  });

  test('their filter is theirs, and the array is the same while nothing changes', async () => {
    open('compare[0][commit]=ccc111&compare[0][filter]=b');
    await waitFor(() => expect(comparison.together[0].loading).toBe(false));
    await waitFor(() => expect(comparison.new_batch.outputs[1]).toBeDefined());
    const { together } = comparison;
    expect(together[0].id).toBe('group/repo/ccc111/default/b');
    expect(together[0].batch.filtered.outputs).toEqual(['8']);
    // a change elsewhere on the page
    act(() => history.replace(`${window.location.pathname}${window.location.search}&selected_views=logs`));
    await waitFor(() => expect(comparison.selected.selected_views).toEqual(['logs']));
    expect(comparison.together).toBe(together);
  });

  test('one at a time: none, whatever is ticked', async () => {
    open('compare=ccc111&together=0');
    expect(comparison.together_mode).toBe('one');
    await waitFor(() => expect(comparison.references[1].commit?.id).toBe('ccc111'));
    const { together } = comparison;
    expect(together).toEqual([]);
    expect(comparison.references.map(r => [r.ticked, r.together])).toEqual([[true, false], [true, false]]);
    expect(requests().filter(url => url.pathname === '/api/v1/commit/ccc111').map(url => url.searchParams.get('with_outputs'))).toEqual(['false']);
    act(() => history.replace(`${window.location.pathname}${window.location.search}&ref_index=1`));
    await waitFor(() => expect(comparison.selected.ref_index).toBe(1));
    expect(comparison.together).toBe(together);
  });

  test('without a mode in the link: what users last chose, and the link wins', () => {
    usePrefsStore.setState({ referencesTogether: false });
    open('compare=ccc111');
    expect(comparison.together_mode).toBe('one');
    expect(comparison.together).toEqual([]);
    act(() => usePrefsStore.setState({ referencesTogether: true }));
    expect(comparison.together_mode).toBe('all');
    expect(comparison.together).toHaveLength(1);
    act(() => history.replace(`${window.location.pathname}${window.location.search}&together=0`));
    expect(comparison.together_mode).toBe('one');
  });

  test('the results shown: new, then the references checked in their order; the base is the reference compared, unless the link says new', () => {
    open('compare=ccc111');
    expect(comparison.sides.map(side => side.key)).toEqual(['new', 'reference', 'reference-2']);
    expect(comparison.sides.map(side => side.is_base)).toEqual([false, true, false]);
    act(() => history.replace(`${window.location.pathname}${window.location.search}&base=new`));
    expect(comparison.sides.map(side => side.is_base)).toEqual([true, false, false]);
    // one at a time: new and the reference compared, like with one reference
    act(() => history.replace(`${window.location.pathname}${window.location.search}&together=0`));
    expect(comparison.sides.map(side => side.key)).toEqual(['new', 'reference']);
  });

  test("while a reference's runs load, its side waits, and the runs aren't matched and sorted again when they arrive", async () => {
    let arrive;
    const fetch_all = fetch.getMockImplementation();
    fetch.mockImplementation(async url => {
      if (String(url).includes('/commit/ccc111') && !String(url).includes('summary')) await new Promise(resolve => { arrive = resolve; });
      return fetch_all(url);
    });
    open('compare=ccc111');
    await waitFor(() => expect(comparison.new_batch.filtered.outputs).toHaveLength(1));
    await waitFor(() => expect(arrive).toBeDefined());
    const [output] = Object.values(comparison.new_batch.outputs);
    expect(comparison.sides[2]).toMatchObject({ key: 'reference-2', loading: true });
    expect(comparison.sides[2].find(output).output).toBeUndefined();
    const { new_batch, sides } = comparison;
    await act(async () => arrive());
    await waitFor(() => expect(comparison.sides[2].loading).toBe(false));
    expect(comparison.sides).not.toBe(sides);
    expect(comparison.sides[2].find(output).output.id).toBe(7);
    expect(comparison.new_batch).toBe(new_batch);
  });

  test('sorting by the change of a metric: vs the reference compared, or by the spread of the results when new is the baseline', async () => {
    const run = (id, input, psnr) => ({ id, test_input_path: input, test_input_database: '/', configurations: [], metrics: { psnr } });
    const by_id = runs => Object.fromEntries(runs.map(r => [r.id, r]));
    const local = {
      abc: commit('abcdef123', by_id([run(1, 'a', 1), run(2, 'b', 10)])),
      fff000: commit('fff000', by_id([run(5, 'a', 2), run(6, 'b', 9)])),
      ccc111: commit('ccc111', by_id([run(7, 'a', 3), run(8, 'b', 4)])),
    };
    const fetch_all = fetch.getMockImplementation();
    fetch.mockImplementation(async url => {
      const id = new URL(url, 'http://localhost').pathname.match(/\/commit\/(abc|fff000|ccc111)/)?.[1];
      return id ? new Response(JSON.stringify(local[id])) : fetch_all(url);
    });
    const sorted = () => comparison.new_batch.filtered.outputs.map(id => comparison.new_batch.outputs[id].test_input_path);
    open('compare=ccc111&sort_by=change:psnr');
    // a: 1 vs 2, -50%. b: 10 vs 9, +11%
    await waitFor(() => expect(sorted()).toEqual(['a', 'b']));
    await waitFor(() => expect(comparison.sides[2].loading).toBe(false));
    // a: from 1 to 3. b: from 4 to 10
    act(() => history.replace(`${window.location.pathname}${window.location.search}&base=new`));
    await waitFor(() => expect(sorted()).toEqual(['b', 'a']));
    // with one reference shown there is one change again
    act(() => history.replace(`${window.location.pathname}${window.location.search}&together=0`));
    await waitFor(() => expect(sorted()).toEqual(['a', 'b']));
  });

  test('with one reference there is nothing to show together', () => {
    open('together=1');
    expect(comparison.together).toEqual([]);
    expect(comparison.references.map(r => r.together)).toEqual([false]);
  });

  test('a copy of a reference has its own id', () => {
    open('compare=fff000&compare=ccc111');
    expect(comparison.references.map(r => r.id)).toEqual(['group/repo/fff000/default/', 'group/repo/fff000/default/#2', 'group/repo/ccc111/default/']);
  });
});
