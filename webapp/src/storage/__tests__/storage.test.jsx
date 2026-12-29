/**
 * Storage usage: users' usage by project, batch, commit, branch and folder, deleting their runs' files.
 * Run with: cd webapp && npm test -- storage/
 */
import { act, cleanup, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { history, RouteMatch } from '../../routing/router';
import { matchAppRoute } from '../../routing/routes';
import { StoragePage, readFilters, storageUrl, views } from '../StoragePage';
import { formatBytes } from '../format';
import { renderWithProviders, code } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const alice = { is_logged: true, user_id: 2, user_name: 'alice', full_name: 'Alice' };
const GB = 1000 ** 3;

const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  // a function can answer later: it returns a promise
  return Promise.resolve(typeof answer === 'function' ? answer(url, init) : [answer, 200]).then(([data, status]) => json(data, status));
});
const calls = (fetch, method, path) => fetch.mock.calls.filter(([url, init]) => (init?.method ?? 'GET') === method && url.startsWith(path));
const lastBody = (fetch, method, path) => JSON.parse(calls(fetch, method, path).at(-1)[1].body);

// like the app's routes (App.jsx): the view follows the URL
const Routed = () => <RouteMatch match={matchAppRoute(useLocation().pathname).match}><StoragePage/></RouteMatch>;
const renderAt = (pathname, user = alice, { siteConfig } = {}) => {
  act(() => history.replace(pathname));
  return renderWithProviders(<HistoryRouter history={history}><Routed/></HistoryRouter>, { user, siteConfig });
};

const overview = {
  updated_at: '2026-10-22T09:00:00Z', building: null, scope: 'me', me: 'alice', can_delete_others: false,
  totals: { bytes: 39 * GB, runs: 6, batches: 3, commits: 2, projects: 2 },
  projects: [
    { project_id: 'proj/a', bytes: 35 * GB, runs: 4, batches: 2, commits: 1, last_run_at: '2026-07-01T00:00:00Z' },
    { project_id: 'proj/b', bytes: 4 * GB, runs: 2, batches: 1, commits: 1, last_run_at: '2026-07-01T00:00:00Z' },
  ],
  top_folders: [{ path: '/algo/proj/outputs/alice', bytes: 39 * GB, runs: 6 }],
};
const batch = props => ({
  key: 1, batch_id: 1, project_id: 'proj/a', ci_commit_id: 10, hexsha: 'a'.repeat(40), branch: 'feature', batch_label: 'big',
  folder: '/algo/proj/outputs/alice/a/big', bytes: 30 * GB, runs: 3, last_run_at: '2026-07-01T00:00:00Z', partial: false,
  users: ['alice'], nb_users: 1, milestone: false, ...props,
});
const items = { items: [batch(), batch({ key: 2, batch_id: 2, batch_label: 'saved', bytes: 5 * GB, milestone: true })], total: 2, totals: { bytes: 35 * GB, runs: 4 }, group: 'batch' };
const preview = props => ({
  owner: 'alice', folder: null, runs: 3, bytes: 30 * GB, batches: 1, commits: 1, projects: [{ project_id: 'proj/a', bytes: 30 * GB }],
  partial_batches: 0, kept: { milestones: { runs: 0, bytes: 0, batches: 0 }, others: { runs: 1, bytes: GB, batches: 1, users: ['bob'] } },
  confirm_phrase: null, ...props,
});

afterEach(() => vi.restoreAllMocks());


describe('Storage usage', () => {
  it('has its route, and keeps what it shows in the URL', () => {
    for (const { id } of views)
      expect(matchAppRoute(`/storage/${id}`)?.match.params.view).toBe(id);
    expect(storageUrl('batches', { scope: 'me', project: 'proj/a', page: '' })).toBe('/storage/batches?project=proj%2Fa');
    expect(readFilters('?scope=all&folder=/x').folder).toBe('/x');
    expect(formatBytes(1234567890)).toBe('1.2 GB');
    expect(formatBytes(512)).toBe('512 B');
  });

  it('shows your usage by project, and opens a project', async () => {
    mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/items': items, 'GET /api/v1/storage/jobs': { jobs: [] } });
    renderAt('/storage');
    expect(await screen.findByTestId('total')).toHaveTextContent('39.0 GB');
    const rows = within(screen.getByRole('table', { name: 'Projects' })).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('proj/a');
    expect(rows[1]).toHaveTextContent('35.0 GB');
    fireEvent.click(within(rows[1]).getByRole('link', { name: 'proj/a' }));
    await waitFor(() => expect(history.location.pathname).toBe('/storage/batches'));
    expect(history.location.search).toBe('?project=proj%2Fa');
  });

  it("doesn't show your own total as everyone's while everyone's loads", async () => {
    let answer_everyone;
    mockApi({
      'GET /api/v1/storage/overview': url => new URL(url, 'http://localhost').searchParams.get('scope') === 'all'
        ? new Promise(resolve => { answer_everyone = () => resolve([{ ...overview, scope: 'all', totals: { ...overview.totals, bytes: 500 * GB } }, 200]); })
        : [overview, 200],
      'GET /api/v1/storage/jobs': { jobs: [] },
    });
    renderAt('/storage');
    expect(await screen.findByTestId('total')).toHaveTextContent('39.0 GB');
    fireEvent.click(screen.getByRole('radio', { name: "Everyone's" }));
    expect(await screen.findByLabelText('Loading the storage usage')).toBeInTheDocument();
    expect(screen.queryByTestId('total')).not.toBeInTheDocument();
    expect(screen.queryByText('No runs')).not.toBeInTheDocument();
    act(() => answer_everyone());
    expect(await screen.findByTestId('total')).toHaveTextContent('500 GB');
    expect(screen.getByText("used by everyone's runs")).toBeInTheDocument();
  });

  it("shows one person's usage, picked from the directory", async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/directory': { users: [{ id: 3, user_name: 'bob', full_name: 'Bob Builder' }], groups: [] },
    });
    renderAt('/storage');
    fireEvent.click(await screen.findByRole('radio', { name: 'Someone…' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Whose runs' }), { target: { value: 'bob' } });
    fireEvent.click(await screen.findByText('Bob Builder'));
    await waitFor(() => expect(history.location.search).toBe('?scope=user&user=bob'));
    await waitFor(() => expect(calls(fetch, 'GET', '/api/v1/storage/overview').at(-1)[0]).toContain('user=bob'));
    expect(screen.getByRole('radio', { name: 'Someone…' })).toBeChecked();
  });

  it("shows the commits' message, author and date, and filters by project, branch or user in a click", async () => {
    const commit = { message: 'Tune the AWB', details: 'Tune the AWB\n\nWith more tests', author: 'Alice Doe', authored_at: '2026-06-30T00:00:00Z' };
    const fetch = mockApi({
      'GET /api/v1/storage/overview': { ...overview, scope: 'all', users: [{ user_name: 'alice', bytes: 30 * GB, runs: 3 }, { user_name: 'bob', bytes: 5 * GB, runs: 1 }] },
      'GET /api/v1/storage/items': { ...items, items: [batch({ commit, users: ['alice', 'bob'], nb_users: 2 })], total: 1 },
      'GET /api/v1/storage/jobs': { jobs: [] },
    });
    renderAt('/storage/batches?scope=all');
    const [row] = within(await screen.findByRole('table', { name: 'Batches' })).getAllByTestId('storage-item');
    expect(within(row).getByText('Tune the AWB')).toHaveAttribute('title', commit.details);
    expect(row).toHaveTextContent('Alice Doe');
    fireEvent.click(within(row).getByRole('button', { name: 'feature' }));
    await waitFor(() => expect(history.location.search).toBe('?scope=all&branch=feature'));
    fireEvent.click(within(row).getByRole('button', { name: 'proj/a' }));
    await waitFor(() => expect(history.location.search).toBe('?scope=all&project=proj%2Fa&branch=feature'));
    fireEvent.click(within(row).getByRole('button', { name: 'bob' }));
    await waitFor(() => expect(history.location.search).toBe('?scope=user&user=bob&project=proj%2Fa&branch=feature'));
    // bob's runs load: everyone's aren't shown as his meanwhile. Clicking the row selects it.
    const [bobs] = within(await screen.findByRole('table', { name: 'Batches' })).getAllByTestId('storage-item');
    fireEvent.click(within(bobs).getByText('3'));
    expect(screen.getByRole('region', { name: 'Selection' })).toHaveTextContent('1 batch selected');
    expect(calls(fetch, 'GET', '/api/v1/storage/items').length).toBeGreaterThan(0);
  });

  it("goes from batches to commits without showing the batches as commits", async () => {
    let answer;
    const commits = new Promise(resolve => { answer = resolve; });
    const commit = { ...batch({ key: 10, labels: ['big', 'nightly'], batches: 2 }), batch_id: undefined, batch_label: undefined };
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      const { pathname, searchParams } = new URL(url, 'http://localhost');
      if (pathname === '/api/v1/storage/overview') return json(overview);
      if (pathname !== '/api/v1/storage/items') return json({ jobs: [] });
      // like the API: a batch counts 1 batch, and has no labels
      if (searchParams.get('group') === 'batch') return json({ ...items, items: [batch({ batches: 1 })], total: 1 });
      return commits.then(() => json({ items: [commit], total: 1, totals: { bytes: 30 * GB, runs: 3 }, group: 'commit' }));
    });
    renderAt('/storage/batches?project=proj/a');
    await screen.findByRole('table', { name: 'Batches' });
    fireEvent.click(screen.getByRole('tab', { name: 'Commits' }));
    await waitFor(() => expect(history.location.pathname).toBe('/storage/commits'));
    expect(screen.queryByRole('table', { name: 'Batches' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Commits' })).not.toBeInTheDocument();
    answer();
    const [row] = within(await screen.findByRole('table', { name: 'Commits' })).getAllByTestId('storage-item');
    expect(within(row).getByRole('link', { name: 'nightly' })).toBeInTheDocument();
  });

  it('cuts long project names in the summary', async () => {
    const long = 'group/team/some/very/long/path/to/tests/products/the-project';
    mockApi({
      'GET /api/v1/storage/overview': { ...overview, projects: [{ ...overview.projects[0], project_id: long }, overview.projects[1]] },
      'GET /api/v1/storage/jobs': { jobs: [] },
    });
    renderAt('/storage');
    const link = within(await screen.findByTestId('projects-total')).getByRole('link', { name: long });
    expect(link.parentElement).toHaveAttribute('title', long);
    expect(link.parentElement).toHaveStyle({ textOverflow: 'ellipsis' });
  });

  it('ranks who uses the most, and opens their runs', async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': { ...overview, scope: 'all' },
      'GET /api/v1/storage/users': {
        users: [
          { user_name: 'bob', bytes: 30 * GB, runs: 10, batches: 4, commits: 2, projects: 2, last_run_at: '2026-07-01T00:00:00Z', top_project: { project_id: 'proj/a', bytes: 25 * GB } },
          { user_name: 'alice', bytes: 10 * GB, runs: 3, batches: 1, commits: 1, projects: 1, last_run_at: '2026-07-01T00:00:00Z', top_project: { project_id: 'proj/b', bytes: 10 * GB } },
        ],
        total: 2, totals: { bytes: 40 * GB, runs: 13 }, me: 'alice', can_delete_others: false,
      },
      'GET /api/v1/storage/items': items,
      'GET /api/v1/storage/jobs': { jobs: [] },
    });
    renderAt('/storage/users?project=proj/a');
    const rows = within(await screen.findByRole('table', { name: 'Users' })).getAllByTestId('storage-user');
    expect(rows[0]).toHaveTextContent('bob');
    expect(rows[0]).toHaveTextContent('75%');
    expect(rows[1]).toHaveTextContent('you');
    expect(new URL(calls(fetch, 'GET', '/api/v1/storage/users').at(-1)[0], 'http://localhost').searchParams.get('project')).toBe('proj/a');
    fireEvent.change(screen.getByRole('textbox', { name: 'Find someone' }), { target: { value: 'ali' } });
    expect(screen.getAllByTestId('storage-user')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Their runs' }));
    await waitFor(() => expect(history.location.pathname).toBe('/storage/batches'));
    expect(history.location.search).toBe('?scope=user&user=alice&project=proj%2Fa');
  });

  it("selects batches, keeps milestones, and deletes after a preview", async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/items': items,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'POST /api/v1/storage/preview': preview(),
      'POST /api/v1/storage/delete': () => [{ job: { id: 5, status: 'queued' }, preview: preview() }, 201],
    });
    renderAt('/storage/batches?project=proj/a');
    const table = await screen.findByRole('table', { name: 'Batches' });
    const rows = within(table).getAllByTestId('storage-item');
    expect(within(rows[1]).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(within(rows[1]).getByText('Milestone')).toBeInTheDocument();
    fireEvent.click(within(rows[0]).getByRole('checkbox'));
    const bar = screen.getByRole('region', { name: 'Selection' });
    expect(bar).toHaveTextContent('1 batch selected · 30.0 GB');
    fireEvent.click(within(bar).getByRole('button', { name: 'Delete the files…' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByTestId('freed')).toHaveTextContent('30.0 GB');
    expect(dialog.getByText(/Other people's runs/)).toBeInTheDocument();
    expect(lastBody(fetch, 'POST', '/api/v1/storage/preview')).toEqual({ group: 'batch', keys: [1], scope: 'me', filters: { project: 'proj/a' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Delete the files of 3 runs' }));
    await waitFor(() => expect(calls(fetch, 'POST', '/api/v1/storage/delete')).toHaveLength(1));
    expect(lastBody(fetch, 'POST', '/api/v1/storage/delete').keys).toEqual([1]);
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument());
  });

  it("finds a monorepo's projects by pattern, selects them all, and deletes their runs at once", async () => {
    const mono = { ...overview, projects: ['mono/cam', 'mono/isp', 'mono/npu'].map((project_id, i) => ({ ...overview.projects[0], project_id, bytes: (3 - i) * GB })) };
    const fetch = mockApi({
      'GET /api/v1/storage/overview': mono,
      'GET /api/v1/storage/items': items,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'POST /api/v1/storage/preview': preview({ projects: mono.projects.map(({ project_id, bytes }) => ({ project_id, bytes })) }),
    });
    renderAt('/storage/projects');
    fireEvent.change(await screen.findByRole('textbox', { name: 'Find projects' }), { target: { value: 'mono/*' } });
    await waitFor(() => expect(history.location.search).toBe('?projects=mono%2F*'));
    // several projects, or patterns: `projects`, the server reads only those people may see
    await waitFor(() => expect(calls(fetch, 'GET', '/api/v1/storage/overview').at(-1)[0]).toContain('projects=mono%2F*'));
    expect(screen.getByText('the projects matching mono/*')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all the projects that match' }));
    const bar = screen.getByRole('region', { name: 'Selected projects' });
    expect(bar).toHaveTextContent('All 3 projects matching mono/* selected · 6.0 GB');
    fireEvent.click(within(bar).getByRole('button', { name: 'Delete their runs…' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText('Everything in the projects matching mono/*')).toBeInTheDocument();
    await waitFor(() => expect(lastBody(fetch, 'POST', '/api/v1/storage/preview')).toEqual({ group: 'batch', scope: 'me', filters: { projects: 'mono/*' } }));
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    // some of them: their ids
    fireEvent.click(within(bar).getByRole('button', { name: 'Clear' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select mono/cam' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select mono/npu' }));
    fireEvent.click(within(screen.getByRole('region', { name: 'Selected projects' })).getByRole('button', { name: 'Show their batches' }));
    await waitFor(() => expect(history.location.pathname).toBe('/storage/batches'));
    expect(readFilters(history.location.search)).toMatchObject({ project: 'mono/cam,mono/npu', projects: '' });
    await waitFor(() => expect(calls(fetch, 'GET', '/api/v1/storage/items').at(-1)[0]).toContain('projects=mono%2Fcam%2Cmono%2Fnpu'));
    expect(screen.getByRole('button', { name: /Delete all your runs that match/ })).toBeInTheDocument();
  });

  it("finds projects by a part of their name, and a commit in every project", async () => {
    const commits = { items: [{ ...batch(), key: 'mono/cam@' + 'a'.repeat(40), labels: ['default'], batches: 1, commit: { message: 'Fix' } }], total: 1, totals: { bytes: 30 * GB, runs: 3 }, group: 'commit' };
    const fetch = mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/items': commits, 'GET /api/v1/storage/jobs': { jobs: [] } });
    renderAt('/storage/commits?projects=cam');
    await waitFor(() => expect(calls(fetch, 'GET', '/api/v1/storage/items').at(-1)[0]).toContain('projects=*cam*'));
    fireEvent.click(await screen.findByRole('button', { name: /in every project/ }));
    await waitFor(() => expect(readFilters(history.location.search)).toMatchObject({ search: 'a'.repeat(40), projects: '', project: '' }));
  });

  it('asks to type a confirmation for big deletions', async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/items': { ...items, total: 120 },
      'GET /api/v1/storage/jobs': { jobs: [] },
      'POST /api/v1/storage/preview': preview({ confirm_phrase: 'delete 120 batches', batches: 120 }),
      'POST /api/v1/storage/delete': () => [{ job: { id: 5 } }, 201],
    });
    renderAt('/storage/batches?project=proj/a');
    await screen.findByRole('table', { name: 'Batches' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select this page' }));
    fireEvent.click(screen.getByRole('button', { name: /Select all 120/ }));
    expect(screen.getByRole('region', { name: 'Selection' })).toHaveTextContent('120 batches selected · 35.0 GB');
    fireEvent.click(screen.getByRole('button', { name: 'Delete the files…' }));
    const dialog = within(await screen.findByRole('dialog'));
    const button = await dialog.findByRole('button', { name: 'Delete the files of 3 runs' });
    expect(button).toBeDisabled();
    fireEvent.change(dialog.getByLabelText(/type/), { target: { value: 'Delete 120 batches' } });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(calls(fetch, 'POST', '/api/v1/storage/delete')).toHaveLength(1));
    // everything that matches: no keys
    expect(lastBody(fetch, 'POST', '/api/v1/storage/delete')).toEqual({ group: 'batch', scope: 'me', filters: { project: 'proj/a' }, confirm: 'Delete 120 batches' });
  });

  it('starts the folders where the runs are, and skips folders that only lead to one', async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/folders': url => {
        const path = new URL(url, 'http://localhost').searchParams.get('path');
        const empty = { bytes: 0, runs: 0, batches: 0 };
        return [path === '/'
          ? { path: '/', skipped: false, children: [{ name: 'algo/proj/outputs/alice', path: '/algo/proj/outputs/alice', bytes: 39 * GB, runs: 6, batches: 3 }], here: empty, partial: empty }
          : { path: '/algo/proj/outputs/alice', skipped: true, children: [{ name: 'a/b/c', path: '/algo/proj/outputs/alice/a/b/c', bytes: 39 * GB, runs: 6, batches: 3 }], here: empty, partial: empty }, 200];
      },
    });
    renderAt('/storage/folders');
    expect(await screen.findByText('Started where the runs are')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'a/b/c' });
    expect(link).toHaveAttribute('href', '/storage/folders?path=%2Falgo%2Fproj%2Foutputs%2Falice%2Fa%2Fb%2Fc');
    expect(new URL(calls(fetch, 'GET', '/api/v1/storage/folders')[0][0], 'http://localhost').searchParams.get('path')).toBe(null);
    // the breadcrumbs' root is "/" itself, not where the runs start
    act(() => history.push('/storage/folders?path=%2F'));
    expect(await screen.findByRole('link', { name: 'algo/proj/outputs/alice' })).toBeInTheDocument();
    expect(screen.queryByText('Started where the runs are')).not.toBeInTheDocument();
  });

  it('says when a project is selected, and shows all projects', async () => {
    mockApi({ 'GET /api/v1/storage/overview': { ...overview, projects: [overview.projects[0]] }, 'GET /api/v1/storage/jobs': { jobs: [] } });
    renderAt('/storage/projects?project=proj/a');
    const table = await screen.findByRole('table', { name: 'Projects' });
    expect(table.parentElement).toHaveTextContent('Only proj/a is shown.');
    expect(screen.getByRole('button', { name: 'All projects' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show all projects' }));
    await waitFor(() => expect(history.location.search).toBe(''));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'All projects' })).not.toBeInTheDocument());
  });

  it("hides other people's usage from who can't see it", async () => {
    mockApi({
      'GET /api/v1/storage/overview': { ...overview, can_see_others: 'none' },
      'GET /api/v1/storage/users': { can_see_others: 'none', users: [], total: 0, totals: { bytes: 0 }, me: 'alice' },
      'GET /api/v1/storage/jobs': { jobs: [] },
    });
    renderAt('/storage/users');
    expect(await screen.findByText('Only your own usage')).toBeInTheDocument();
    expect(screen.queryByRole('radiogroup', { name: 'Whose runs' })).not.toBeInTheDocument();
    expect(screen.queryByText("Everyone's")).not.toBeInTheDocument();
  });

  it('finds the runs in a folder from a quota alert', async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/folders': url => {
        const path = new URL(url, 'http://localhost').searchParams.get('path');
        return [path
          ? { path, children: [{ name: 'a', path: `${path}/a`, bytes: 30 * GB, runs: 3, batches: 1 }], here: { bytes: 0, runs: 0, batches: 0 }, partial: { bytes: 0, runs: 0, batches: 0 } }
          : { path: '/', children: [{ name: 'algo', path: '/algo', bytes: 39 * GB, runs: 6, batches: 3 }], here: { bytes: 0, runs: 0, batches: 0 }, partial: { bytes: 0, runs: 0, batches: 0 } }, 200];
      },
      'POST /api/v1/storage/preview': preview({ folder: '/algo/proj/outputs/alice' }),
    });
    renderAt('/storage/folders');
    fireEvent.click(await screen.findByText('/algo/proj/outputs/alice'));
    await waitFor(() => expect(history.location.search).toBe('?path=%2Falgo%2Fproj%2Foutputs%2Falice'));
    expect(await screen.findByText('known to QA-Board here')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Delete the files of these runs…' }));
    await screen.findByRole('dialog');
    await waitFor(() => expect(calls(fetch, 'POST', '/api/v1/storage/preview')).toHaveLength(1));
    expect(lastBody(fetch, 'POST', '/api/v1/storage/preview')).toEqual({ group: 'batch', scope: 'me', filters: { folder: '/algo/proj/outputs/alice' } });
  });

  it('shows the deletions in progress, and explains quota differences', async () => {
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [{ id: 5, kind: 'delete_runs', status: 'running', created_at: new Date().toISOString(), params: { description: '1 batch (30.0 GB)' }, progress: { runs_deleted: 2, bytes_deleted: 20 * GB, batches_done: 0, batches_total: 1, errors: { permission: 1 } } }] },
    });
    renderAt('/storage');
    const deletion = await screen.findByTestId('deletion-5');
    expect(deletion).toHaveTextContent('20.0 GB freed, 2 runs deleted');
    expect(within(deletion).getByRole('button', { name: /1 error/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "Why does IT's quota say something else?" }));
    expect(await screen.findByText(code(/du -sh \/algo\/proj\/outputs\/alice/))).toBeInTheDocument();
    expect(screen.getByText(code(/-user alice/))).toBeInTheDocument();
  });

  it("shows the batches' folders, and the Folders tab, where people open the server's folders", async () => {
    mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/items': items, 'GET /api/v1/storage/jobs': { jobs: [] } });
    renderAt('/storage/batches');
    const table = await screen.findByRole('table', { name: 'Batches' });
    expect(within(table).getByRole('columnheader', { name: 'Folder' })).toBeInTheDocument();
    expect(table).toHaveTextContent('/algo/proj/outputs/alice/a/big');
    expect(screen.getByRole('tab', { name: 'Folders' })).toBeInTheDocument();
  });

  it("speaks of projects, commits and runs, not of the server's folders, where people don't open them", async () => {
    mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/items': items, 'GET /api/v1/storage/jobs': { jobs: [] } });
    renderAt('/storage/batches', alice, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    const table = await screen.findByRole('table', { name: 'Batches' });
    expect(within(table).queryByRole('columnheader', { name: 'Folder' })).not.toBeInTheDocument();
    expect(table).not.toHaveTextContent('/algo/proj/outputs');
    expect(table).toHaveTextContent('30.0 GB');
    expect(within(table).getByRole('link', { name: 'big' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Folders' })).not.toBeInTheDocument();
    // its help is about the storage people open, with shell commands
    expect(screen.queryByRole('button', { name: "Why does IT's quota say something else?" })).not.toBeInTheDocument();
  });
});


describe('Leftovers, rules, exports and untracked files', () => {
  const rules = {
    project: null, settings: {},
    rules: [{ kind: 'garbage_collect', schedule: 'old', when: 'every day at 02:00 (UTC)', next_run_at: '2026-10-23T02:00:00Z', projects: '*', dry_run: false,
      title: 'Old results are deleted', detail: 'The files of runs on commits without new runs for 1month are deleted.', keeps: 'Milestones are kept.', after: '1month' }],
  };

  it('shows what deleted runs left, and the deletion rules', async () => {
    mockApi({
      'GET /api/v1/storage/overview': { ...overview, totals: { ...overview.totals, deleted: { runs: 4, bytes: 2 * GB, unmeasured: 0 } }, exports: { count: 2, bytes: 3 * GB, linked_bytes: GB } },
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/rules': rules,
    });
    renderAt('/storage');
    expect(await screen.findByTestId('deleted-leftovers')).toHaveTextContent('2.0 GB');
    expect(screen.getByTestId('deleted-leftovers')).toHaveTextContent('left by 4 deleted runs');
    expect(screen.getByTestId('exports-total')).toHaveTextContent('3.0 GB');
    const rule = await screen.findByTestId('deletion-rule');
    expect(rule).toHaveTextContent('Old results are deleted');
    expect(rule).toHaveTextContent('every day at 02:00 (UTC)');
  });

  it('sums up many deletion rules in a line, until asked', async () => {
    const rule = rules.rules[0];
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/rules': { ...rules, rules: [rule, { ...rule, kind: 'hard_delete', title: 'Deleted runs are deleted for good' }, { ...rule, kind: 'delete_artifacts', title: 'Old artifacts are deleted' }] },
    });
    renderAt('/storage');
    expect(await screen.findByTestId('deletion-rules-summary')).toHaveTextContent('Old results are deleted · Deleted runs are deleted for good · Old artifacts are deleted');
    expect(screen.queryByTestId('deletion-rule')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show the 3 rules' }));
    expect(await screen.findAllByTestId('deletion-rule')).toHaveLength(3);
    expect(screen.queryByTestId('deletion-rules-summary')).not.toBeInTheDocument();
  });

  it('says when nothing deletes results', async () => {
    mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/items': items, 'GET /api/v1/storage/jobs': { jobs: [] }, 'GET /api/v1/storage/rules': { rules: [], settings: {}, project: 'proj/a' } });
    renderAt('/storage/batches?project=proj/a');
    expect(await screen.findByTestId('deletion-rules')).toHaveTextContent("Nothing deletes this project's results automatically");
  });

  const exports = {
    exports: [
      { id: 1, path: '/algo/proj/outputs/aa/bbb/share/1234abcd', project_id: 'proj/a', hexsha: 'a'.repeat(40), batch_label: 'big', created_by: 'alice', owner: 'alice', source: 'web',
        created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: 3 * GB, linked_bytes: 3 * GB, files: 30, measured_at: '2026-10-02T00:00:00Z', exports: 2, exported_by: ['alice', 'bob'],
        in_chosen_folder: false, can_delete: true },
      { id: 2, path: '/algo/exports/bob/x', project_id: null, created_by: 'bob', owner: 'bob', source: 'scan', bytes: GB, linked_bytes: 0, files: 3, exports: 0,
        in_chosen_folder: false, can_delete: false },
      { id: 3, path: '/algo/team/review', project_id: 'proj/a', created_by: null, owner: 'alice', source: 'scan', bytes: GB, linked_bytes: 0, files: 9, exports: 0,
        in_chosen_folder: true, can_delete: false },
    ],
    totals: { count: 3, bytes: 5 * GB, linked_bytes: 3 * GB },
  };

  it('lists exports, explains links, and deletes them', async () => {
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': exports,
      'POST /api/v1/storage/exports/delete': () => [{ job: { id: 9 } }, 201],
    });
    renderAt('/storage/exports?scope=all');
    const [mine, bobs, chosen] = await screen.findAllByTestId('export');
    expect(within(mine).getByText('Links to the runs')).toBeInTheDocument();
    expect(within(mine).getByText('2 exports in this folder')).toBeInTheDocument();
    expect(within(bobs).queryByRole('checkbox')).not.toBeInTheDocument();
    // a folder someone chose, where others have files: alice can't delete it
    expect(within(chosen).getByText('In a folder someone chose')).toBeInTheDocument();
    expect(within(chosen).queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.click(within(mine).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    expect(await screen.findByText(/that space is freed only once the runs are deleted too/)).toBeInTheDocument();
    // bob exported into alice's folder too: deleting it deletes his export
    expect(screen.getByTestId('others-exported')).toHaveTextContent('Others exported into this folder too: bob.');
    fireEvent.click(screen.getByRole('button', { name: 'Delete 1 export' }));
    await waitFor(() => expect(calls(fetch, 'POST', '/api/v1/storage/exports/delete')).toHaveLength(1));
    expect(lastBody(fetch, 'POST', '/api/v1/storage/exports/delete')).toEqual({ ids: [1] });
  });

  it('lists the zips QA-Board prepares, their state, and a Download button once ready', async () => {
    const archive = { id: 4, public_id: 'abcdefghijklmnop', path: '/algo/exports/.archives/0123/p-abc-night.zip', name: 'night', project_id: 'proj/a', created_by: 'alice', owner: 'alice', source: 'web',
      created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: 300 * 1024 ** 2, linked_bytes: 0, files: 8, exports: 1, exported_by: ['alice'], in_chosen_folder: false, can_delete: true,
      destination: 'archive', filename: 'p-abc-night.zip', expires_at: '2026-10-09T00:00:00Z', progress: { files: 8, done: 8, failed: 0 } };
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': { exports: [
        { ...archive, state: 'done', download_url: '/api/v1/exports/abcdefghijklmnop/download' },
        { ...archive, id: 5, public_id: 'bbcdefghijklmnop', state: 'running', expires_at: null, progress: { files: 8, done: 3, failed: 0 } },
      ], totals: { count: 2, bytes: 600 * 1024 ** 2, linked_bytes: 0 } },
    });
    renderAt('/storage/exports?export=abcdefghijklmnop');
    const [ready, running] = await screen.findAllByTestId('export');
    expect(ready).toHaveAttribute('aria-current', 'true');
    expect(within(ready).getByText('p-abc-night.zip')).toBeInTheDocument();
    expect(within(ready).getByText('Ready')).toBeInTheDocument();
    expect(within(ready).getByRole('button', { name: 'Download' })).toHaveAttribute('href', '/api/v1/exports/abcdefghijklmnop/download');
    // no path to copy or measure: it's a zip, not a folder
    expect(within(ready).queryByRole('button', { name: /^(Copy|Measure)/ })).not.toBeInTheDocument();
    expect(within(running).getByText('Preparing')).toBeInTheDocument();
    expect(within(running).getByText('3/8 files')).toBeInTheDocument();
    expect(within(running).queryByRole('button', { name: 'Download' })).not.toBeInTheDocument();
  });

  it("lists the exports in the project's bucket, with their s3:// URL to copy", async () => {
    const url = 's3://team/qaboard/exports/alice/2026-10-01-night-0123abcd/';
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': { exports: [{ id: 6, public_id: 'cbcdefghijklmnop', path: url, name: 'night', project_id: 'proj/a', created_by: 'alice', owner: 'alice', source: 'web',
        created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: 300 * 1024 ** 2, linked_bytes: 0, files: 12, exports: 1, exported_by: ['alice'], in_chosen_folder: false,
        can_delete: true, destination: 'bucket', filename: null, state: 'done', expires_at: null, progress: { files: 8, done: 8, failed: 0 }, bucket_url: url,
        sync_command: `aws s3 sync ${url} 2026-10-01-night-0123abcd`, console_url: 'https://s3.console.aws.amazon.com/s3/buckets/team' }], totals: { count: 1, bytes: 300 * 1024 ** 2, linked_bytes: 0 } },
    });
    renderAt('/storage/exports');
    const [row] = await screen.findAllByTestId('export');
    expect(within(row).getByText(url)).toBeInTheDocument();
    expect(within(row).getByText('Ready')).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: `Copy ${url}` })).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Open in the AWS console' })).toHaveAttribute('href', 'https://s3.console.aws.amazon.com/s3/buckets/team');
    expect(within(row).queryByRole('button', { name: 'Download' })).not.toBeInTheDocument();
  });

  // the email's Download link, once refused, or the dialog's link: the export at the top, and why
  it('shows the export a link names at the top, and says why its download was refused', async () => {
    const archive = { id: 4, public_id: 'abcdefghijklmnop', path: '/algo/exports/.archives/0123/p-abc-night.zip', name: 'night', project_id: 'proj/a', hexsha: '0123456789abcdef', batch_label: 'default',
      created_by: 'alice', owner: 'alice', source: 'web', created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: 300 * 1024 ** 2, linked_bytes: 0, files: 8, exports: 1,
      exported_by: ['alice'], in_chosen_folder: false, can_delete: false, destination: 'archive', destination_label: 'A zip to download', where: 'p-abc-night.zip', filename: 'p-abc-night.zip',
      state: 'done', expires_at: '2026-10-09T12:00:00Z', progress: { files: 8, done: 8, failed: 0 } };
    let linked = { ...archive, deleted_at: '2026-10-09T13:00:00Z' };
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': () => [{ exports: [], totals: { count: 0, bytes: 0, linked_bytes: 0 }, linked }],
    });
    renderAt('/storage/exports?export=abcdefghijklmnop&problem=export_gone');
    const top = await screen.findByRole('region', { name: 'This export' });
    expect(top).toHaveTextContent('This zip expired on October 9');
    expect(within(top).getByRole('link', { name: 'Export again from its commit' })).toHaveAttribute('href', '/proj/a/commit/0123456789abcdef?batch=default');
    expect(new URL(calls(fetch, 'GET', '/api/v1/storage/exports')[0][0], 'http://localhost').searchParams.get('export')).toBe('abcdefghijklmnop');
    cleanup();

    linked = { ...archive, state: 'failed', message: 'The disk is full.', expires_at: null };
    renderAt('/storage/exports?export=abcdefghijklmnop&problem=export_failed');
    const failed = await screen.findByRole('region', { name: 'This export' });
    expect(failed).toHaveTextContent('The export failedThe disk is full.');
    expect(within(failed).getByRole('link', { name: 'Export again from its commit' })).toBeInTheDocument();
    cleanup();

    linked = { ...archive, state: 'running', expires_at: null, progress: { files: 8, done: 3, failed: 0 } };
    renderAt('/storage/exports?export=abcdefghijklmnop&problem=export_not_ready');
    const running = await screen.findByRole('region', { name: 'This export' });
    expect(running).toHaveTextContent("Preparing p-abc-night.zipIt's being prepared: its Download button shows here when it's ready.3 of 8 files");
    cleanup();

    // not theirs, or never was
    linked = null;
    renderAt('/storage/exports?export=zzzzzzzzzzzzzzzz&problem=not_found');
    expect(await screen.findByRole('region', { name: 'This export' })).toHaveTextContent("This export isn't hereIt doesn't exist, or isn't yours");
  });

  it("says the files of exports to a bucket QA-Board doesn't delete in stay there", async () => {
    const url = 's3://team/qaboard/exports/alice/proj/a/2026-10-01-night-0123abcd/';
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': { exports: [{ id: 6, public_id: 'cbcdefghijklmnop', path: url, name: 'night', project_id: 'proj/a', created_by: 'alice', owner: 'alice', source: 'web',
        created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: 300 * 1024 ** 2, linked_bytes: 0, files: 12, exports: 1, exported_by: ['alice'], in_chosen_folder: false,
        can_delete: true, destination: 'bucket', where: url, state: 'done', bucket_url: url, bucket_deletes: false }], totals: { count: 1, bytes: 300 * 1024 ** 2, linked_bytes: 0 } },
    });
    renderAt('/storage/exports');
    const [row] = await screen.findAllByTestId('export');
    fireEvent.click(within(row).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    expect(await screen.findByTestId('kept-in-bucket')).toHaveTextContent("The files of 1 export stay in the bucket: its owners don't let QA-Board delete there.");
  });

  it("lists the exports written on team machines, where they are, and that deleting them leaves the files there", async () => {
    const written = { id: 6, public_id: 'cbcdefghijklmnop', path: 'agent:lab:results/alice/proj/a/2026-10-01-night-0123abcd', name: 'night', project_id: 'proj/a', created_by: 'alice', owner: 'alice', source: 'web',
      created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z', bytes: null, linked_bytes: 0, files: 8, exports: 1, exported_by: ['alice'], in_chosen_folder: false, can_delete: true,
      destination: 'agent', where: 'results/alice/proj/a/2026-10-01-night-0123abcd on lab', agent: { name: 'lab', root: 'results', folder: 'alice/proj/a/2026-10-01-night-0123abcd' }, state: 'done', agent_path: '/data/results/alice/proj/a/2026-10-01-night-0123abcd', progress: { files: 8, done: 8, failed: 0 } };
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': { exports: [written, { ...written, id: 7, public_id: 'dbcdefghijklmnop', state: 'queued', agent_path: undefined }], totals: { count: 2, bytes: 0, linked_bytes: 0 } },
    });
    renderAt('/storage/exports');
    const [done, queued] = await screen.findAllByTestId('export');
    expect(within(done).getByText('/data/results/alice/proj/a/2026-10-01-night-0123abcd')).toBeInTheDocument();
    expect(within(done).getByText('On lab')).toBeInTheDocument();
    expect(within(done).getByText('Done')).toBeInTheDocument();
    expect(within(done).queryByRole('button', { name: /^(Download|Copy|Measure)/ })).not.toBeInTheDocument();
    expect(within(queued).getByText('results/alice/proj/a/2026-10-01-night-0123abcd on lab')).toBeInTheDocument();
    expect(within(queued).getByText('Waiting for lab')).toBeInTheDocument();
    fireEvent.click(within(done).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    expect(await screen.findByTestId('on-agents')).toHaveTextContent("1 export is on team machines: QA-Board forgets it, and its files stay there. Those still being written are stopped: their machine removes what it wrote.");
    // only folders are shared with others
    expect(screen.getByRole('alertdialog')).not.toHaveTextContent('People you shared them with');
    expect(screen.queryByTestId('active')).not.toBeInTheDocument();
    // deleting one still being made stops it
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(within(done).getByRole('checkbox'));
    fireEvent.click(within(queued).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    expect(await screen.findByTestId('active')).toHaveTextContent('It is still being made: QA-Board stops it.');
    expect(screen.getByRole('button', { name: 'Stop and delete 1 export' })).toBeInTheDocument();
  });

  it('warns that deleting an export in a folder someone chose deletes the whole folder', async () => {
    mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/exports': { ...exports, exports: exports.exports.map(e => ({ ...e, can_delete: true })) },
    });
    renderAt('/storage/exports?scope=all', { ...alice, user_name: 'ines', is_admin: true });
    const chosen = (await screen.findAllByTestId('export'))[2];
    fireEvent.click(within(chosen).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    expect(await screen.findByText(/1 export is in a folder someone chose/)).toBeInTheDocument();
    expect(screen.getByText(/everything in it is deleted, not only what was exported/)).toBeInTheDocument();
  });

  it("shows what the latest scan found that QA-Board doesn't track, and deletes what's yours", async () => {
    const entry = props => ({ path: '/algo/proj/outputs/alice/tmp', kind: 'untracked_files', bytes: 5 * GB, untracked_bytes: 5 * GB, files: 100, kinds: { untracked_files: 5 * GB },
      owners: { alice: 5 * GB }, owner: 'alice', only_yours: true, deletable: true, action: null, ref: {}, newest_mtime: '2026-01-01T00:00:00Z', ...props });
    const fetch = mockApi({
      'GET /api/v1/storage/overview': overview,
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/untracked': {
        scan: { id: 3, finished_at: '2026-10-21T00:00:00Z', roots: [] }, user: 'alice',
        totals: { bytes: 7 * GB, by_kind: { untracked_files: 5 * GB, untracked_export: 2 * GB } },
        entries: [entry(), entry({ path: '/algo/proj/outputs/shared', only_yours: false, owners: { alice: GB, bob: GB } })],
      },
      'POST /api/v1/storage/untracked/delete': () => [{ job: { id: 10 } }, 201],
    });
    renderAt('/storage/untracked');
    const [yours, shared] = await screen.findAllByTestId('untracked');
    expect(screen.getByText(/that you own and QA-Board doesn't track/)).toHaveTextContent('7.0 GB');
    expect(within(shared).queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.click(within(yours).getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete…' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete 5.0 GB' }));
    await waitFor(() => expect(calls(fetch, 'POST', '/api/v1/storage/untracked/delete')).toHaveLength(1));
    expect(lastBody(fetch, 'POST', '/api/v1/storage/untracked/delete')).toEqual({ paths: ['/algo/proj/outputs/alice/tmp'] });
  });

  it("shows admins everyone's untracked files, with their owners", async () => {
    const admin = { ...alice, user_name: 'ines', is_admin: true };
    const fetch = mockApi({
      'GET /api/v1/storage/overview': { ...overview, scope: 'all' },
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/untracked': {
        scan: { id: 3, finished_at: '2026-10-21T00:00:00Z', roots: [] }, user: null,
        totals: { bytes: 2 * GB, by_kind: { untracked_run: 2 * GB } },
        entries: [{ path: '/algo/proj/outputs/bob/stray', kind: 'untracked_run', bytes: 2 * GB, untracked_bytes: 2 * GB, files: 3, kinds: { untracked_run: 2 * GB },
          owners: { bob: 2 * GB }, owner: 'bob', only_yours: false, deletable: true, action: null, ref: {}, newest_mtime: null }],
      },
    });
    renderAt('/storage/untracked?scope=all', admin);
    const [row] = await screen.findAllByTestId('untracked');
    expect(new URL(calls(fetch, 'GET', '/api/v1/storage/untracked')[0][0], 'http://localhost').searchParams.get('scope')).toBe('all');
    expect(screen.getByText(/found on disk, that QA-Board doesn't track/)).toHaveTextContent('2.0 GB');
    expect(within(screen.getByRole('table', { name: 'Not tracked' })).getByRole('columnheader', { name: 'Owner' })).toBeInTheDocument();
    expect(row).toHaveTextContent('bob');
    expect(within(row).getByRole('checkbox')).toBeInTheDocument();
  });

  it("tells users who pick everyone's that they only see their own untracked files", async () => {
    mockApi({
      'GET /api/v1/storage/overview': { ...overview, scope: 'all' },
      'GET /api/v1/storage/jobs': { jobs: [] },
      'GET /api/v1/storage/untracked': { scan: { id: 3, finished_at: '2026-10-21T00:00:00Z', roots: [] }, user: 'alice', totals: { bytes: 0, by_kind: {} }, entries: [] },
    });
    renderAt('/storage/untracked?scope=all');
    expect(await screen.findByText(/Only admins see other people's files/)).toBeInTheDocument();
    expect(screen.getByText(/nothing big of yours/)).toBeInTheDocument();
  });

  it('explains how to find untracked files before any scan', async () => {
    mockApi({ 'GET /api/v1/storage/overview': overview, 'GET /api/v1/storage/jobs': { jobs: [] }, 'GET /api/v1/storage/untracked': { scan: null, totals: {}, entries: [] } });
    renderAt('/storage/untracked');
    expect(await screen.findByText("The storage wasn't scanned yet")).toBeInTheDocument();
  });
});
