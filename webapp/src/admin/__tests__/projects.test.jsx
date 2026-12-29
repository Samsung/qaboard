/**
 * Admin → Projects, and Admin → Storage → Database: what to clean, and cleaning it.
 * Run with: cd webapp && npx vitest run src/admin/__tests__/projects.test.jsx
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { Projects, exactly } from '../Projects';
import { Database } from '../Database';
import { JobDetail } from '../JobDetail';
import { fromParams, toParams, validateParams } from '../JobForm';
import { progressSummary } from '../jobs';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = Array.isArray(answer) ? answer : [answer, 200];
  return json(data, status);
});
const sent = (fetch, method, path) => fetch.mock.calls
  .filter(([url, init]) => (init?.method ?? 'GET') === method && new URL(url, 'http://localhost').pathname === path)
  .map(([, init]) => init?.body ? JSON.parse(init.body) : null);
const renderAt = (pathname, ui) => {
  act(() => history.replace(pathname));
  return renderWithProviders(<HistoryRouter history={history}>{ui}</HistoryRouter>);
};

const project = (project_id, props) => ({
  project_id, runs: 0, deleted_runs: 0, deleted_percent: null, bytes: 0, deleted_bytes: 0, deleted_unmeasured: 0, batches: 0, commits: 0,
  inputs: 0, inputs_all_deleted: 0, people: 0, last_run_at: null, created_at: null, archived_at: null, ...props,
});
const overview = {
  updated_at: '2026-10-20T10:00:00Z',
  totals: { runs: 1010, deleted_runs: 3001, deleted_percent: 74.8, bytes: 5e9, deleted_bytes: 2e6, deleted_unmeasured: 4, batches: 12, commits: 9, inputs: 40 },
  projects: [
    project('group/big', { runs: 1000, deleted_runs: 1, deleted_percent: 0.1, bytes: 4e9, inputs: 30, last_run_at: new Date().toISOString() }),
    project('group/old[1]', { runs: 10, deleted_runs: 3000, deleted_percent: 99.7, bytes: 1e9, deleted_bytes: 2e6, deleted_unmeasured: 4, inputs: 20, last_run_at: '2020-01-01T00:00:00Z' }),
    project('empty', { archived_at: '2026-01-01T00:00:00Z' }),
  ],
};
const routes = {
  'GET /api/v1/admin/projects': overview,
  'GET /api/v1/admin/usage/projects': { projects: [{ project_id: 'group/big', people: 7, ci_runs: 100, people_runs: 20, status: 'active' }, { project_id: 'group/old[1]', people: 0, ci_runs: 0, people_runs: 0, status: 'quiet' }] },
  'POST /api/v1/admin/jobs/estimate': { total: 2900, projects: { 'group/old[1]': 2900 }, timeout: false },
  'POST /api/v1/admin/jobs': [{ id: 12, kind: 'hard_delete', dry_run: true }, 201],
};
const rows = () => within(screen.getByRole('table', { name: 'Projects' })).getAllByRole('row').slice(1).map(row => within(row).getByRole('link').textContent);

afterEach(() => vi.restoreAllMocks());


describe('Admin → Projects', () => {
  it('shows the runs, the share deleted, and who used the projects lately', async () => {
    mockApi(routes);
    renderAt('/admin/projects', <Projects/>);
    const big = (await screen.findByRole('link', { name: 'group/big' })).closest('tr');
    expect(big).toHaveTextContent('1,000');
    expect(big).toHaveTextContent('<1% (1)');
    await waitFor(() => expect(big).toHaveTextContent('120'));
    expect(screen.getByRole('link', { name: 'group/old[1]' }).closest('tr')).toHaveTextContent('>99% (3,000)');
    expect(screen.getByText('75% of all runs, still in the database')).toBeInTheDocument();
    expect(await screen.findByText('Quiet')).toBeInTheDocument();
  });

  it('sorts, and filters from the URL', async () => {
    mockApi(routes);
    renderAt('/admin/projects', <Projects/>);
    await screen.findByRole('table', { name: 'Projects' });
    expect(rows()).toEqual(['group/big', 'group/old[1]', 'empty']);
    fireEvent.click(screen.getByRole('button', { name: 'Deleted' }));
    expect(rows()).toEqual(['group/old[1]', 'group/big', 'empty']);
    fireEvent.change(screen.getByRole('combobox', { name: 'Which projects' }), { target: { value: 'mostly_deleted' } });
    expect(rows()).toEqual(['group/old[1]']);
    expect(history.location.search).toBe('?show=mostly_deleted');
    fireEvent.change(screen.getByRole('combobox', { name: 'Which projects' }), { target: { value: 'all' } });
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find projects' }), { target: { value: 'BIG' } });
    expect(rows()).toEqual(['group/big']);
  });

  it('purges the deleted runs of the projects selected, and only those, saying how many', async () => {
    const fetch = mockApi(routes);
    renderAt('/admin/projects', <Projects/>);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select group/old[1]' }));
    expect(screen.getByRole('region', { name: 'Selected projects' })).toHaveTextContent('1 project: 10 runs (1.0 GB), 3,000 deleted (2.0 MB left)');
    fireEvent.click(screen.getByRole('button', { name: 'Purge deleted runs…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Purge deleted runs' });
    await waitFor(() => expect(within(dialog).getByRole('status')).toHaveTextContent('2,900 deleted runs to purge'));
    fireEvent.change(within(dialog).getByLabelText('Runs created over'), { target: { value: '' } });
    const params = { projects: ['group/old[[]1]'], runs: 'deleted' };
    await waitFor(() => expect(sent(fetch, 'POST', '/api/v1/admin/jobs/estimate').at(-1)).toEqual({ kind: 'hard_delete', params }));
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Purge 2,900 runs' }));
    await waitFor(() => expect(sent(fetch, 'POST', '/api/v1/admin/jobs')).toEqual([{ kind: 'hard_delete', params: { ...params, dry_run: false } }]));
    await waitFor(() => expect(history.location.pathname).toBe('/admin/jobs/12'));
  });

  it('never cleans a project that the filter hides', async () => {
    mockApi(routes);
    renderAt('/admin/projects', <Projects/>);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select the projects listed' }));
    expect(screen.getByRole('region', { name: 'Selected projects' })).toHaveTextContent('3 projects');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find projects' }), { target: { value: 'old' } });
    expect(screen.getByRole('region', { name: 'Selected projects' })).toHaveTextContent('1 project:');
  });

  it('deletes old results after a dry run, and says why the server refuses', async () => {
    const fetch = mockApi({ ...routes, 'POST /api/v1/admin/jobs': [{ error: 'Job #3 is already queued', job: { id: 3 } }, 409] });
    renderAt('/admin/projects', <Projects/>);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select group/big' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete old results…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Delete old results' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Dry run' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Job #3 is already queued');
    expect(sent(fetch, 'POST', '/api/v1/admin/jobs')).toEqual([{ kind: 'garbage_collect', params: { projects: ['group/big'], older_than: '3months', dry_run: true } }]);
    expect(within(dialog).getByRole('link', { name: 'See job #3' })).toHaveAttribute('href', expect.stringContaining('/admin/jobs/3'));
  });

  it('selects exactly a project, whatever characters its id has', () => {
    expect(exactly('a/b')).toBe('a/b');
    expect(exactly('a[1]*?')).toBe('a[[]1][*][?]');
  });
});


describe('Admin → Storage → Database', () => {
  const database = {
    bytes: 10e9, areas: { scans: 6e9, jobs: 1e9, runs: 2e9 }, schedule: null, last_job: null,
    tables: [
      { name: 'outputs', area: 'runs', bytes: 2e9, index_bytes: 1e9, rows: 5000, dead_rows: 0 },
      { name: 'storage_scan_entries', area: 'scans', bytes: 6e9, index_bytes: 4e9, rows: 9000000, dead_rows: 12 },
    ],
  };
  const db_routes = {
    'GET /api/v1/admin/database': database,
    'POST /api/v1/admin/jobs/estimate': { scans: 7, scan_rows: 8e6, scan_bytes: 5e9, jobs: 1, job_errors: 30, timeout: false },
    'POST /api/v1/admin/jobs': [{ id: 5, kind: 'clean_history' }, 201],
  };

  it('says what takes space, and deletes the old scans and jobs', async () => {
    const fetch = mockApi(db_routes);
    renderAt('/admin/storage/database', <Database/>);
    expect(await screen.findByText('60% of the database')).toBeInTheDocument();
    const names = within(screen.getByRole('table', { name: 'Tables' })).getAllByRole('row').slice(1).map(row => row.querySelector('code').textContent);
    expect(names).toEqual(['storage_scan_entries', 'outputs']);
    const region = screen.getByRole('region', { name: 'Old scans and jobs' });
    await waitFor(() => expect(region).toHaveTextContent('7 old scans (about 5.0 GB, 8,000,000 rows) and 1 job that ended over 3 months ago'));
    fireEvent.click(within(region).getByRole('button', { name: 'Delete them…' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: /Give the space back/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete them' }));
    await waitFor(() => expect(sent(fetch, 'POST', '/api/v1/admin/jobs')).toEqual([{ kind: 'clean_history', params: { delete_scans: true, keep_scans: 1, delete_jobs: true, jobs_older_than: '3months', compact: true, dry_run: false } }]));
    await waitFor(() => expect(history.location.pathname).toBe('/admin/jobs/5'));
  });

  it('has nothing to delete, and offers to do it every week', async () => {
    const fetch = mockApi({ ...db_routes, 'POST /api/v1/admin/jobs/estimate': { scans: 0, scan_rows: 0, scan_bytes: 0, jobs: 0, job_errors: 0, timeout: false }, 'POST /api/v1/admin/job-schedules': [{ id: 1, name: 'x' }, 201] });
    renderAt('/admin/storage/database', <Database/>);
    expect(await screen.findByText(/There are no old ones to delete/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete them…' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Do it every week…' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Schedule' }));
    await waitFor(() => expect(sent(fetch, 'POST', '/api/v1/admin/job-schedules')).toHaveLength(1));
    expect(sent(fetch, 'POST', '/api/v1/admin/job-schedules')[0]).toMatchObject({
      name: 'Old scans and jobs', kind: 'clean_history', cron: '40 4 * * 0', enabled: true,
      params: { delete_scans: true, keep_scans: 1, delete_jobs: true, jobs_older_than: '3months', compact: false, dry_run: false },
    });
  });

  it("checks the job's form, which has no projects", () => {
    expect(toParams('clean_history', fromParams('clean_history'))).toEqual({ delete_scans: true, keep_scans: 1, delete_jobs: true, jobs_older_than: '3months', compact: false, dry_run: true });
    const errors = changes => Object.keys(validateParams('clean_history', { ...fromParams('clean_history'), ...changes }));
    expect(errors({})).toEqual([]);
    expect(errors({ keep_scans: '0' })).toEqual(['keep_scans']);
    expect(errors({ jobs_older_than: 'soon' })).toEqual(['jobs_older_than']);
    expect(errors({ delete_scans: false, delete_jobs: false })).toEqual(['delete_scans']);
    expect(progressSummary({ kind: 'clean_history', progress: { scans_deleted: 1, jobs_deleted: 20, database_bytes_freed: 5e9 } })).toBe('1 scan and 20 jobs deleted, the database is 5.0 GB smaller');
  });

  it('deletes a finished job from its page', async () => {
    const job = { id: 7, kind: 'hard_delete', description: 'x', params: {}, status: 'done', progress: {}, log: [], created_at: '2026-10-20T10:00:00Z' };
    const fetch = mockApi({ 'GET /api/v1/admin/jobs/7': job, 'DELETE /api/v1/admin/jobs/7': { deleted: 7 } });
    renderAt('/admin/jobs/7', <JobDetail id="7"/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete this job' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete the job' }));
    await waitFor(() => expect(sent(fetch, 'DELETE', '/api/v1/admin/jobs/7')).toHaveLength(1));
    await waitFor(() => expect(history.location.pathname).toBe('/admin/jobs'));
  });
});
