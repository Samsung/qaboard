/**
 * Admin → Settings → Smart search: where the indexing of the inputs stands (api/admin_smart_search.py).
 * Run with: cd webapp && npm test -- smartSearch
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../../routing/router';

import { SmartSearchPanel } from '../SmartSearchPanel';
import { progressSummary } from '../../jobs';
import { renderWithProviders } from '../../../test-utils';
import { toaster } from '../../../toaster';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const admin = { is_logged: true, user_id: 1, user_name: 'root', full_name: 'Root', is_admin: true };

const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : Array.isArray(answer) ? answer : [answer, 200];
  return json(data, status);
});

const job = { id: 42, public_id: null, kind: 'index_inputs', status: 'done', created_at: '2026-12-15T10:00:00Z', started_at: '2026-12-15T10:00:01Z', finished_at: '2026-12-15T10:10:00Z',
  progress: { model: 'ViT-B-32', inputs_indexed: 1200, inputs_without_image: 40, inputs_left: 3600 } };
const stats = {
  model: 'ViT-B-32',
  inputs: { all: 9000, covered: 8000 },
  indexed: { total: 4000, from_files: 3900, from_previews: 100 },
  waiting: 3500, to_retry: 100, missing_files: 60,
  skipped: { total: 540, reasons: [
    { reason: 'no_thumbnail', label: 'Not an image', count: 400, final: true, extensions: [{ extension: 'csv', count: 390 }, { extension: '', count: 10 }],
      examples: [{ input_id: 7, database: '/data', path: 'tables/scores.csv', error: 'no_thumbnail' }] },
    { reason: 'not_on_server', label: 'Not on the server', count: 140, final: false, extensions: [{ extension: 'png', count: 140 }], examples: [] },
  ] },
  projects: [{ project_id: 'algo/denoise', inputs: 5000, indexed: 3000, waiting: 1800, skipped: 200 }],
  projects_total: 1,
  models: [{ model: 'ViT-B-32', indexed: 4000, skipped: 540, last_at: '2026-12-15T10:10:00Z' }, { model: 'RN50', indexed: 2000, skipped: 0, last_at: '2026-11-01T00:00:00Z' }],
};
const answer = (props = {}) => ({
  service: { configured: true, available: true, model: 'ViT-B-32', error: null }, enabled: true, stats, jobs: [job],
  schedule: { id: 1, cron: '*/10 * * * *', enabled: true, description: 'Index inputs for smart search, 120 a minute for 10 minutes', params: {} },
  ...props,
});

afterEach(() => vi.restoreAllMocks());

const render = () => {
  act(() => history.replace('/admin/settings?group=smart_search'));
  return renderWithProviders(<HistoryRouter history={history}><SmartSearchPanel/></HistoryRouter>, { user: admin });
};


describe('SmartSearchPanel', () => {
  it('says how many inputs are indexed, waiting and skipped, why, and how the job does', async () => {
    mockApi({ 'GET /api/v1/admin/smart-search': answer() });
    render();
    const panel = within(await screen.findByTestId('smart-search-panel'));
    expect(panel.getByText('Indexing')).toBeInTheDocument();
    expect(panel.getByText(/of the 9,000 on the server/)).toBeInTheDocument();
    const legend = within(panel.getByRole('list', { name: 'Inputs by state' }));
    // what's due again counts as waiting, not skipped
    expect(legend.getByText('Indexed').closest('li')).toHaveTextContent('Indexed 4,00050%');
    expect(legend.getByText('Waiting').closest('li')).toHaveTextContent('Waiting 3,600');
    expect(legend.getByText('Skipped').closest('li')).toHaveTextContent('Skipped 440');
    expect(panel.getByText(/· 1,200 inputs indexed, 40 without an image, 3,600 left/)).toBeInTheDocument();
    expect(panel.getByText(/about 3 runs to go/)).toBeInTheDocument();
    // why, which files, and whether they're tried again
    const reasons = within(panel.getByRole('table', { name: 'Skipped inputs by reason' }));
    expect(reasons.getByText('.csv 390')).toBeInTheDocument();
    expect(reasons.getByText('no extension 10')).toBeInTheDocument();
    expect(reasons.getByText('Not tried again')).toBeInTheDocument();
    expect(reasons.getByText('Tried again after 7 days')).toBeInTheDocument();
    fireEvent.click(reasons.getByRole('button', { name: 'Not an image' }));
    expect(reasons.getByText('/data/tables/scores.csv')).toBeInTheDocument();
    expect(within(panel.getByRole('table', { name: 'Inputs by project' })).getByText('60%')).toBeInTheDocument();
    expect(panel.getByText('RN50')).toBeInTheDocument();
  });

  it('tries skipped inputs again when admins ask', async () => {
    const fetch = mockApi({
      'GET /api/v1/admin/smart-search': answer(),
      'POST /api/v1/admin/smart-search/retry': { inputs: 400, model: 'ViT-B-32' },
    });
    const toast = vi.spyOn(toaster, 'show').mockImplementation(() => '');
    render();
    const reasons = within(await screen.findByRole('table', { name: 'Skipped inputs by reason' }));
    // only those the job doesn't try again by itself
    expect(reasons.getAllByRole('button', { name: 'Try again' })).toHaveLength(1);
    fireEvent.click(reasons.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(fetch.mock.calls.some(([url, init]) => init?.method === 'POST' && String(url).endsWith('/api/v1/admin/smart-search/retry'))).toBe(true));
    const [, init] = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(init.body)).toEqual({ reasons: ['no_thumbnail'] });
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'The next runs try 400 inputs again' })));
  });

  it('says when there is no service, or it does not answer', async () => {
    mockApi({ 'GET /api/v1/admin/smart-search': answer({ service: { configured: false, available: false, model: null, error: null }, stats: null, jobs: [], schedule: null }) });
    const { unmount } = render();
    expect(await screen.findByText('No service')).toBeInTheDocument();
    expect(screen.getByText('QABOARD_EMBEDDINGS_URL')).toBeInTheDocument();
    unmount();
    vi.restoreAllMocks();
    mockApi({ 'GET /api/v1/admin/smart-search': answer({ service: { configured: true, available: false, model: null, error: "The embeddings service didn't answer: ConnectionError" } }) });
    render();
    expect(await screen.findByText('Service unavailable')).toBeInTheDocument();
    expect(screen.getByText(/didn't answer: ConnectionError/)).toBeInTheDocument();
  });

  it('sums up the runs of the job', () => {
    expect(progressSummary({ kind: 'index_inputs', progress: { inputs_indexed: 1, inputs_left: 0 } })).toBe('1 input indexed, none left');
    expect(progressSummary({ kind: 'index_inputs', progress: {} })).toBe('0 inputs indexed');
  });
});
