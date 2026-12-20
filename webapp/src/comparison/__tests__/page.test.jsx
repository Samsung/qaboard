// The header, the run cards and the Metrics table read who is shown, the anchor and each reference's runs from the
// same place (useComparison().sides): they agree, whatever users check.
// Run with: cd webapp && npm test -- comparison/__tests__/page
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider, useComparison } from '../../hooks';
import { history, matchRoutes, RouteMatch } from '../../router';
import { routes } from '../../routes';
import { makeQueryClient } from '../../test-utils';
import { ComparisonHeader } from '../../components/ComparisonHeader';
import { TableKpi } from '../../components/tables';
import { usePrefsStore } from '../../stores/prefs';
import { RunComparison } from '../RunComparison';
import { several_shown } from '../sides';

const a = 'a'.repeat(40), b = 'b'.repeat(40), e = 'e'.repeat(40);
const run = (id, input, psnr, configurations = ['base']) => ({ id, test_input_path: input, test_input_database: '/', configurations, extra_parameters: {}, platform: 'linux', metrics: { psnr } });
const commits = {
  [a]: [run(1, 'x.png', 32), run(2, 'y.png', 30)],
  [b]: [run(11, 'x.png', 31), run(12, 'y.png', 31)],
  // another configuration for x, and no run of y
  [e]: [run(21, 'x.png', 29, ['awb-v2'])],
};
const commit = id => ({
  id, branch: id === b ? 'master' : 'feature', message: `Commit ${id.slice(0, 3)}`, committer_name: 'Ada', authored_datetime: '2026-09-01T10:00:00Z', data: {},
  batches: { default: { id: 1, label: 'default', data: {}, valid_outputs: commits[id].length, outputs: Object.fromEntries(commits[id].map(r => [r.id, r])) } },
});

// like the commit page: a card per run when several results are shown, and the Metrics table
const Body = () => {
  const { new_batch, ref_batch, sides } = useComparison();
  return <>
    {several_shown(sides) && new_batch.filtered.outputs.map(id => <div key={id} data-testid={`card-${new_batch.outputs[id].test_input_path}`}>
      <RunComparison sides={sides} output_new={new_batch.outputs[id]} output_ref={ref_batch.outputs[new_batch.outputs[id].reference_id]} metrics={{ main_metrics: ['psnr'], available_metrics: {} }}/>
    </div>)}
    <TableKpi new_batch={new_batch} ref_batch={ref_batch} metrics={['psnr']}/>
  </>;
};
const Page = () => {
  const { pathname } = useLocation();
  const { match } = matchRoutes(routes, pathname);
  return <RouteMatch match={match}><ComparisonProvider><ComparisonHeader/><Body/></ComparisonProvider></RouteMatch>;
};
const header = () => within(screen.getByRole('region', { name: 'What we compare' }));
const columns = () => [...document.querySelectorAll('thead th.side-header')].map(th => th.textContent);

beforeEach(() => {
  usePrefsStore.setState({ referencesTogether: true, comparisonDetails: 'line' });
  vi.stubGlobal('fetch', vi.fn(async url => {
    const { pathname } = new URL(url, 'http://localhost');
    if (pathname.startsWith('/api/v1/project')) return new Response(JSON.stringify({ git: {}, qatools_config: { project: { reference_branch: 'master' } } }));
    const id = pathname.match(/^\/api\/v1\/commit\/(\w+)$/)?.[1];
    return new Response(JSON.stringify(id ? commit(id) : pathname === '/api/v1/commit/' ? commit(b) : {}));
  }));
});
afterEach(() => vi.unstubAllGlobals());
// Blueprint's popovers don't clear their delays when they unmount
afterAll(() => new Promise(resolve => setTimeout(resolve, 1000)));

test('the header, the cards and the table show the same results, and agree on the runs that differ', async () => {
  act(() => history.replace(`/p/commit/${a}?reference=${b}&compare=${e}`));
  render(<QueryClientProvider client={makeQueryClient()}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
  await waitFor(() => expect(columns()).toEqual(['new', 'master', 'eeeeeee']));
  const strip = (input, side) => screen.getByTestId(`card-${input}`).querySelector(`.qa-strip-side[data-side="${side}"]`);
  // what the row of eeeeeee says is what its runs say on the cards
  await waitFor(() => expect(header().getByText('1 ≠ config · 1 no run').closest('.qa-row')).toHaveTextContent('eeeeeee'));
  expect(within(strip('x.png', 'reference-2')).getByText('≠ config')).toBeInTheDocument();
  expect(within(strip('y.png', 'reference-2')).getByText('no run')).toBeInTheDocument();
  expect(header().getAllByText(/≠|no run/)).toHaveLength(1);
  expect(header().getByText('anchor').closest('.qa-row')).toHaveTextContent('master');

  // unchecked: it leaves the cards and the table, and with one reference shown there is no anchor to choose
  fireEvent.click(header().getByRole('checkbox', { name: 'Show eeeeeee' }));
  await waitFor(() => expect(columns()).toEqual([]));
  expect(document.querySelector('.qa-run-comparison')).toBeNull();
  expect(header().queryByText('anchor')).not.toBeInTheDocument();
  expect(header().queryByRole('button', { name: /the anchor$/ })).not.toBeInTheDocument();
  expect(header().queryByText('1 ≠ config · 1 no run')).not.toBeInTheDocument();
  // the table of two results
  expect([...document.querySelectorAll('tbody tr')].map(tr => tr.querySelectorAll('td').length)).toEqual([2, 2]);
});
