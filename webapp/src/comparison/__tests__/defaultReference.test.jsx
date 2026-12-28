// What a commit's page compares with when nobody chose, in projects with and without a CI.
// Run with: cd webapp && npm test -- comparison/__tests__/defaultReference
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider, useComparison } from '../useComparison';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { routes } from '../../routing/routes';
import { makeQueryClient } from '../../test-utils';
import { ComparisonHeader } from '../../commitPage/ComparisonHeader';

const [a, b, c] = ['a', 'b', 'c'].map(letter => letter.repeat(40));
const focal = '@alice| loss/focal', bobs = '@bob| loss/focal', other = '@alice| backbone';
// labels: "nightly", or ["nightly", { inputs: ['y'], ...more of its runs }]: on the input "x" by default
const commit = (id, labels, branch = 'main') => ({
  id, branch, message: `Commit ${id.slice(0, 3)}`, committer_name: 'Ada', authored_datetime: `2026-09-0${'cba'.indexOf(id[0]) + 1}T10:00:00Z`, data: {},
  batches: Object.fromEntries(labels.map(one => [one].flat()).map(([label, { inputs = ['x'], pending = [], ...run } = {}], i) => [label, {
    id: i + 1, label, data: {}, valid_outputs: 1, latest_output_datetime: '2026-09-03T12:00:00',
    outputs: Object.fromEntries(inputs.map((input, j) => [`${id[0]}${i}${j}`, { id: `${id[0]}${i}${j}`, test_input_path: input, test_input_database: '/', configurations: [], extra_parameters: {}, platform: 'linux', metrics: { loss: 1 }, is_pending: pending.includes(input), ...run }])),
  }])),
});

let asked;
// commits: { id: labels }, latest: the reference branch's latest, batches: the experiment's, the latest first
// same_inputs: the batches that ran the same inputs, [commit, label, shared, total]. Without it, the server doesn't know them
const show = async (search, { commits, latest, batches = [], same_inputs, fails = false }) => {
  asked = [];
  vi.stubGlobal('fetch', vi.fn(async url => {
    const { pathname, searchParams } = new URL(url, 'http://localhost');
    if (pathname === '/api/v1/batches' && searchParams.get('experiment')) {
      asked.push(Object.fromEntries(searchParams));
      return fails ? new Response('{}', { status: 400 }) : new Response(JSON.stringify(batches.map(([id, label]) => ({ label, commit: { id } }))));
    }
    if (pathname === '/api/v1/batches' && searchParams.get('same_inputs_as')) {
      asked.push(Object.fromEntries(searchParams));
      return new Response(JSON.stringify(same_inputs?.map(([id, label, shared, total]) => ({ id: `${id[0]}-${label}`, label, project: 'p', commit: { id }, same_inputs: { shared, total } })) ?? [{ label: 'any' }]));
    }
    if (pathname.startsWith('/api/v1/project')) return new Response(JSON.stringify({ git: {}, qatools_config: { project: { reference_branch: 'main' } } }));
    const id = pathname.match(/^\/api\/v1\/commit\/(\w*)$/)?.[1];
    return new Response(JSON.stringify(id === undefined ? {} : commit(id || latest, commits[id || latest])));
  }));
  act(() => history.replace(`/p/commit/${a}${search}`));
  render(<QueryClientProvider client={makeQueryClient()}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
};
const Compared = () => {
  const { new_batch, ref_batch, ref_commit } = useComparison();
  return <p data-testid="compared">{ref_commit && !ref_commit.is_loaded ? 'loading' : `${new_batch.label} vs ${ref_batch.label || 'nothing'}`}</p>;
};
const Page = () => {
  const { match } = matchRoutes(routes, useLocation().pathname);
  return <RouteMatch match={match}><ComparisonProvider><ComparisonHeader/><Compared/></ComparisonProvider></RouteMatch>;
};
const compared = text => waitFor(() => expect(screen.getByTestId('compared')).toHaveTextContent(text));
const query = () => new URLSearchParams(window.location.search);
const header = () => within(screen.getByRole('region', { name: 'What we compare' }));
const page_of = label => `?batch=${encodeURIComponent(label)}`;

afterEach(() => vi.unstubAllGlobals());

test("without a CI, an experiment is compared with its previous runs, whoever ran them", async () => {
  await show(page_of(focal), { commits: { [a]: [focal, other], [b]: [other], [c]: [bobs, other] }, latest: b, batches: [[a, bobs], [c, bobs]] });
  await compared(`${focal} vs ${bobs}`);
  expect([query().get('reference'), query().get('batch_ref')]).toEqual([c, bobs]);
  // those before its own
  expect(asked).toEqual([{ project: 'p', experiment: 'loss/focal', to: '2026-09-03T12:00:00', limit: '20' }]);
  expect(await header().findByText('Previous runs')).toBeInTheDocument();
});

test('also when its commit is the latest of the reference branch', async () => {
  await show(page_of(focal), { commits: { [a]: [focal], [c]: [focal] }, latest: a, batches: [[a, focal], [c, focal]] });
  await compared(`${focal} vs ${focal}`);
  await waitFor(() => expect(query().get('reference')).toBe(c));
});

test("the reference branch's own runs of the experiment come first", async () => {
  await show(page_of(focal), { commits: { [a]: [focal], [b]: [other, bobs] }, latest: b });
  await compared(`${focal} vs ${bobs}`);
  expect(query().get('reference')).toBe(b);
  expect(asked).toEqual([]);
});

test('without previous runs, nothing rather than another experiment', async () => {
  await show(page_of(focal), { commits: { [a]: [focal], [b]: [other] }, latest: b });
  await compared(`${focal} vs nothing`);
  expect(query().get('reference')).toBe('');
  expect(await header().findByText('No reference: pick one')).toBeInTheDocument();
});

test.each([
  ["with a CI, an experiment is compared with the CI's results", page_of(focal), { commits: { [a]: ['default', focal], [b]: ['default', other] }, latest: b }, `${focal} vs default`],
  ["the CI's results, with the reference's", '', { commits: { [a]: ['default', focal], [b]: ['default'] }, latest: b }, 'default vs default'],
  ['the reference people chose stays', `${page_of(focal)}&reference=${b}`, { commits: { [a]: [focal], [b]: [other] }, latest: b }, `${focal} vs ${other}`],
])('%s', async (_, search, server, text) => {
  await show(search, server);
  await compared(text);
  await waitFor(() => expect(query().get('reference')).toBe(b));
  expect(asked).toEqual([]);
});

test('when the server refuses, as before', async () => {
  await show(page_of(focal), { commits: { [a]: [focal], [b]: [other] }, latest: b, fails: true });
  await compared(`${focal} vs ${other}`);
  await waitFor(() => expect(query().get('reference')).toBe(b));
});

describe('links to a batch, that ask for the same batch of the reference', () => {
  const link_to = label => `${page_of(label)}&batch_ref=${encodeURIComponent(label)}`;

  test("on the reference commit, it's compared with the CI's results, not with itself", async () => {
    await show(link_to(focal), { commits: { [a]: ['default', focal] }, latest: a });
    await compared(`${focal} vs default`);
    expect(asked).toEqual([]);
  });

  test("it's compared with the reference's, also when the CI has results", async () => {
    await show(link_to('nightly'), { commits: { [a]: ['default', 'nightly'], [b]: ['default', 'nightly'] }, latest: b });
    await compared('nightly vs nightly');
    expect(query().get('batch_ref')).toBe('nightly');
  });

  test("an experiment is compared with its previous runs, never with another experiment", async () => {
    await show(link_to(focal), { commits: { [a]: [focal], [b]: [other], [c]: [bobs] }, latest: b, batches: [[a, focal], [c, bobs]] });
    await compared(`${focal} vs ${bobs}`);
    expect(query().get('reference')).toBe(c);
  });

  test("or with nothing", async () => {
    await show(link_to(focal), { commits: { [a]: [focal], [b]: [other] }, latest: b, batches: [[a, focal]] });
    await compared(`${focal} vs nothing`);
    expect(query().get('reference')).toBe('');
  });
});

describe("when the reference's results are on other inputs", () => {
  const night = { inputs: ['night/1', 'night/2'] };
  const commits = { [a]: [['night-v2', night]], [b]: ['default'], [c]: [['night-v1', night]] };

  test('it takes the batch that ran the most of them, and says why', async () => {
    await show(page_of('night-v2'), { commits, latest: b, same_inputs: [[c, 'night-v1', 2, 2], [b, 'part', 1, 2]] });
    await compared('night-v2 vs night-v1');
    expect([query().get('reference'), query().get('batch_ref')]).toEqual([c, 'night-v1']);
    expect(asked).toEqual([{ project: 'p', same_inputs_as: '1', limit: '20' }]);
    expect(await header().findByText('Picked for you: same 2 inputs')).toBeInTheDocument();
  });

  test('or none, rather than one with few of them', async () => {
    await show(page_of('night-v2'), { commits, latest: b, same_inputs: [[c, 'night-v1', 2, 5]] });
    await compared('night-v2 vs nothing');
    expect(query().get('reference')).toBe('');
  });

  test.each([
    ['one input in common is enough to keep the reference', page_of('night-v2'), { ...commits, [b]: [['default', { inputs: ['night/1', 'day'] }]] }],
    ['the reference people chose stays', `${page_of('night-v2')}&reference=${b}`, commits],
  ])('%s', async (_, search, some) => {
    await show(search, { commits: some, latest: b, same_inputs: [[c, 'night-v1', 2, 2]] });
    await compared('night-v2 vs default');
    await waitFor(() => expect(query().get('reference')).toBe(b));
    expect(asked).toEqual([]);
  });

  test('without one, inputs that may have been renamed keep the reference: people can pair their names', async () => {
    const renamed = { ...commits, [a]: [['night-v2', { inputs: ['v2/one', 'v2/two'] }]], [b]: [['default', { inputs: ['v1/one', 'v1/two'] }]] };
    await show(page_of('night-v2'), { commits: renamed, latest: b, same_inputs: [] });
    await compared('night-v2 vs default');
    await waitFor(() => expect(query().get('reference')).toBe(b));
  });

  test('while its runs wait or run, more may come: the page only offers one', async () => {
    await show(page_of('night-v2'), { commits: { ...commits, [a]: [['night-v2', { ...night, pending: ['night/2'] }]] }, latest: b, same_inputs: [[c, 'night-v1', 2, 2]] });
    await compared('night-v2 vs default');
    await waitFor(() => expect(query().get('reference')).toBe(b));
  });

  test('a server that does not know them: as before', async () => {
    await show(page_of('night-v2'), { commits, latest: b });
    await compared('night-v2 vs default');
    await waitFor(() => expect(query().get('reference')).toBe(b));
  });

  test('runs started from code are only compared with the same experiment: all share their dataset', async () => {
    const from_code = { inputs: ['coco'], data: { sdk: {} } };
    const trained = { [a]: [[focal, from_code]], [b]: ['default'], [c]: [[bobs, from_code]] };
    await show(page_of(focal), { commits: trained, latest: b, same_inputs: [[c, other, 1, 1]] });
    await compared(`${focal} vs nothing`);
    expect(query().get('reference')).toBe('');
  });

  test("...its previous runs, also when the CI's results are there", async () => {
    const from_code = { inputs: ['coco'], data: { sdk: {} } };
    await show(page_of(focal), { commits: { [a]: [[focal, from_code]], [b]: ['default'], [c]: [[bobs, from_code]] }, latest: b, same_inputs: [[b, other, 1, 1], [c, bobs, 1, 1]] });
    await compared(`${focal} vs ${bobs}`);
    expect(await header().findByText('Previous runs')).toBeInTheDocument();
  });
});
