// What a commit's page compares with when nobody chose, in projects with and without a CI.
// Run with: cd webapp && npm test -- comparison/__tests__/defaultReference
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider, useComparison } from '../../hooks';
import { history, matchRoutes, RouteMatch } from '../../router';
import { routes } from '../../routes';
import { makeQueryClient } from '../../test-utils';
import { ComparisonHeader } from '../../components/ComparisonHeader';

const [a, b, c] = ['a', 'b', 'c'].map(letter => letter.repeat(40));
const focal = '@alice| loss/focal', bobs = '@bob| loss/focal', other = '@alice| backbone';
const commit = (id, labels, branch = 'main') => ({
  id, branch, message: `Commit ${id.slice(0, 3)}`, committer_name: 'Ada', authored_datetime: `2026-09-0${'cba'.indexOf(id[0]) + 1}T10:00:00Z`, data: {},
  batches: Object.fromEntries(labels.map((label, i) => [label, {
    id: i + 1, label, data: {}, valid_outputs: 1, latest_output_datetime: '2026-09-03T12:00:00',
    outputs: { [`${id[0]}${i}`]: { id: `${id[0]}${i}`, test_input_path: 'x', test_input_database: '/', configurations: [], extra_parameters: {}, platform: 'linux', metrics: { loss: 1 } } },
  }])),
});

let asked;
// commits: { id: labels }, latest: the reference branch's latest, batches: the experiment's, the latest first
const show = async (search, { commits, latest, batches = [], fails = false }) => {
  asked = [];
  vi.stubGlobal('fetch', vi.fn(async url => {
    const { pathname, searchParams } = new URL(url, 'http://localhost');
    if (pathname === '/api/v1/batches' && searchParams.get('experiment')) {
      asked.push(Object.fromEntries(searchParams));
      return fails ? new Response('{}', { status: 400 }) : new Response(JSON.stringify(batches.map(([id, label]) => ({ label, commit: { id } }))));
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
