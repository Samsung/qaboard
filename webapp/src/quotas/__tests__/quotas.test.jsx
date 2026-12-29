// Storage quotas: what people see of their limits, what owners and admins set, asking for more and deciding
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';
import { MyQuotas, QuotaBanner } from '../MyQuotas';
import { ProjectQuotas } from '../ProjectQuotas';
import { AdminQuotas } from '../AdminQuotas';
import { toBytes, toSize } from '../Meter';
import { storageUrl } from '../../storage/StoragePage';

const GB = 1000 ** 3;
const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  return answer ? json(answer) : json({});
});
const bodies = (fetch, path) => fetch.mock.calls.filter(([url, init]) => init?.method === 'POST' && new URL(url, 'http://localhost').pathname === path).map(([, init]) => JSON.parse(init.body));
const render = ui => {
  act(() => history.replace('/storage/quotas'));
  return renderWithProviders(<HistoryRouter history={history}>{ui}</HistoryRouter>, { user: { is_logged: true, user_name: 'alice' } });
};
afterEach(() => vi.restoreAllMocks());

const meter = (used, limit, props = {}) => ({
  subject: 'member', id: 'alice', place: 'server', used, limit, ratio: limit ? used / limit : null,
  state: limit === null ? 'unlimited' : used >= limit ? 'over' : used / limit >= 0.8 ? 'warning' : 'ok',
  source: limit === null ? null : { subject: 'member', scope: 'team/a', user_name: '*', default: true, note: '' }, ...props,
});
const mine = {
  mode: 'enforce', currency: 'USD', me: 'alice', limited: true, user: meter(60 * GB, 500 * GB),
  projects: [{ project: 'team/a', member: { server: meter(48 * GB, 50 * GB) }, limits: { server: meter(300 * GB, 1000 * GB) }, groups: [], can_manage: false }],
  requests: [],
};
const project = {
  mode: 'enforce', currency: 'USD', project: 'team/a', can_manage: true, is_admin: false, places: ['server'], own_bucket: null,
  limits: { server: meter(300 * GB, 1000 * GB, { source: { subject: 'project', scope: 'team/a', user_name: '', default: false } }) }, groups: [],
  member_default: { server: { limit: 50 * GB, own: false } }, sees_members: true, unknown: null,
  members: [{ user_name: 'alice', server: meter(48 * GB, 50 * GB) }, { user_name: 'bob', server: meter(2 * GB, 50 * GB) }],
  costs: { server: { price_per_tb_month: 20, monthly: 6 } },
  requests: [{ id: 7, subject: 'member', scope: 'team/a', user_name: 'alice', place: 'server', about: 'alice in team/a', requested: 100 * GB, status: 'pending',
    message: 'Raw files of the new sensor', user: { user_name: 'alice', full_name: 'Alice' }, now: meter(48 * GB, 50 * GB), decided_by_owners: true }],
};

describe('sizes', () => {
  it('are typed in decimal units', () => {
    expect(toBytes({ value: '1.5', unit: 'TB' })).toBe(1500 * GB);
    expect(toBytes({ value: '0,5', unit: 'GB' })).toBe(GB / 2);
    expect([toBytes({ value: '', unit: 'GB' }), toBytes({ value: 'lots', unit: 'GB' }), toBytes({ value: '-1', unit: 'GB' })]).toEqual([null, null, null]);
    expect(toSize(2000 * GB)).toEqual({ value: '2', unit: 'TB' });
    expect(toSize(50 * GB)).toEqual({ value: '50', unit: 'GB' });
    expect(toSize(5_000_000)).toEqual({ value: '5', unit: 'MB' });
  });
});

describe('Your new runs this month', () => {
  it('shows them against the limit admins set, and warns near it', async () => {
    mockApi({
      'GET /api/v1/storage/quotas': { ...mine, limited: false, user: meter(0, null), projects: [] },
      'GET /api/v1/limits/me': { runs: { period: '2026-12', limit: 500, used: 450, resets_at: '2027-01-01T00:00:00Z', exempt: null, counted_for: null }, requests_per_minute: null },
    });
    render(<MyQuotas storageUrl={storageUrl}/>);
    const card = await screen.findByTestId('runs-this-month');
    expect(within(card).getByRole('meter', { name: 'New runs this month' })).toHaveAttribute('aria-valuetext', '450 of 500');
    expect(card).toHaveTextContent('January 1 (UTC)');
    expect(card).toHaveTextContent("ask QA-Board's administrators");
    // no storage quota: said too
    expect(screen.getByText('No storage quota limits you')).toBeInTheDocument();
  });

  it('shows nothing without a limit', async () => {
    mockApi({ 'GET /api/v1/storage/quotas': mine, 'GET /api/v1/limits/me': { runs: { period: '2026-12', limit: null, used: 0, exempt: 'admin' } } });
    render(<MyQuotas storageUrl={storageUrl}/>);
    expect(await screen.findByTestId('quota-project')).toBeInTheDocument();
    expect(screen.queryByTestId('runs-this-month')).not.toBeInTheDocument();
  });
});

describe('Your quotas', () => {
  it('shows how full each limit is, and asks the owners for more', async () => {
    const fetch = mockApi({ 'GET /api/v1/storage/quotas': mine, 'POST /api/v1/storage/quotas/requests': { id: 1 } });
    render(<MyQuotas storageUrl={storageUrl}/>);
    const card = await screen.findByTestId('quota-project');
    expect(card).toHaveTextContent('team/a');
    expect(within(card).getByRole('meter', { name: 'You' })).toHaveAttribute('aria-valuetext', '48.0 GB of 50.0 GB');
    expect(card).toHaveTextContent('Nearly full');
    // only owners ask the administrators for their project
    expect(within(card).getAllByRole('button', { name: /Ask for more/ })).toHaveLength(1);
    fireEvent.click(within(card).getByRole('button', { name: 'Ask for more: You in team/a' }));
    const dialog = await screen.findByRole('form', { name: 'Ask for more storage' });
    expect(dialog).toHaveTextContent("The project's owners decide");
    // twice the limit is suggested; less than the limit can't be asked
    expect(within(dialog).getByRole('textbox', { name: 'New limit' })).toHaveValue('100');
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'New limit' }), { target: { value: '20' } });
    expect(within(dialog).getByRole('button', { name: 'Ask' })).toBeDisabled();
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'New limit' }), { target: { value: '80' } });
    fireEvent.change(within(dialog).getByRole('textbox', { name: /Why/ }), { target: { value: 'New sensor' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ask' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas/requests')).toEqual([
      { subject: 'member', scope: 'team/a', place: 'server', limit: 80 * GB, message: 'New sensor' }]));
  });

  it('says when nothing limits you, and lists your requests', async () => {
    const fetch = mockApi({ 'GET /api/v1/storage/quotas': { ...mine, user: meter(1, null), projects: [],
      requests: [{ id: 3, subject: 'user', scope: '', place: 'server', about: 'alice, all projects together', requested: 900 * GB, status: 'pending', decided_by_owners: false }] } });
    render(<MyQuotas storageUrl={storageUrl}/>);
    expect(await screen.findByText('No storage quota limits you')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel the request for alice, all projects together' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas/requests/3')).toEqual([{ decision: 'cancel' }]));
  });

  it('warns on the Storage usage page only when a limit is nearly reached', async () => {
    mockApi({ 'GET /api/v1/storage/quotas': mine });
    const { unmount } = render(<QuotaBanner quotasUrl="/storage/quotas"/>);
    const banner = await screen.findByTestId('quota-banner');
    expect(banner).toHaveTextContent('Your storage quota in team/a is 96% full');
    expect(within(banner).getByRole('link', { name: 'ask for more' })).toHaveAttribute('href', '/storage/quotas');
    unmount();
    vi.restoreAllMocks();
    const fetch = mockApi({ 'GET /api/v1/storage/quotas': { ...mine, projects: [] } });
    render(<QuotaBanner quotasUrl="/storage/quotas"/>);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByTestId('quota-banner')).not.toBeInTheDocument();
  });
});

describe("A project's quotas", () => {
  it('lets owners raise someone, and ask the administrators for the project', async () => {
    const fetch = mockApi({ 'GET /api/v1/storage/quotas/project': project, 'POST /api/v1/storage/quotas': {} });
    render(<ProjectQuotas project="team/a"/>);
    const rows = await screen.findAllByTestId('quota-member');
    expect(rows.map(row => row.textContent)).toEqual([expect.stringContaining('alice'), expect.stringContaining('bob')]);
    expect(rows[0]).toHaveTextContent('default');
    // what the administrators give the project isn't the owners' to change
    const card = screen.getByTestId('quota-server');
    expect(card).toHaveTextContent('≈ 6.00 USD / month');
    expect(within(card).queryByRole('button', { name: /^(Change|Set a limit):/ })).not.toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Ask for more for the project' })).toBeInTheDocument();
    expect(screen.getByTestId('member-default')).toHaveTextContent("50.0 GB (the server's default)");

    fireEvent.click(screen.getByRole('button', { name: 'Change the limit of alice' }));
    const dialog = await screen.findByRole('form', { name: 'Storage limit of alice' });
    // a default isn't theirs to go back from
    expect(within(dialog).queryByRole('button', { name: /Back to the default/ })).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Limit' }), { target: { value: '200' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas')).toEqual([
      { subject: 'member', scope: 'team/a', user_name: 'alice', place: 'server', limit: 200 * GB, note: '' }]));
  });

  it('lets owners approve a request with another size, or deny it', async () => {
    const fetch = mockApi({ 'GET /api/v1/storage/quotas/project': project, 'POST /api/v1/storage/quotas/requests/7': {} });
    render(<ProjectQuotas project="team/a"/>);
    const request = await screen.findByTestId('quota-request-7');
    expect(request).toHaveTextContent('Alice (alice) asks for 100 GB for alice in team/a');
    expect(request).toHaveTextContent('Now 50.0 GB, 48.0 GB used');
    expect(request).toHaveTextContent('Raw files of the new sensor');
    fireEvent.change(within(request).getByRole('textbox', { name: 'Limit for Alice (alice)' }), { target: { value: '75' } });
    fireEvent.change(within(request).getByRole('textbox', { name: 'Answer to Alice (alice)' }), { target: { value: 'Until March' } });
    fireEvent.click(within(request).getByRole('button', { name: 'Approve Alice (alice)' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas/requests/7')).toEqual([{ decision: 'approve', limit: 75 * GB, answer: 'Until March' }]));
  });

  it('shows the others only what they may see', async () => {
    mockApi({ 'GET /api/v1/storage/quotas/project': { ...project, can_manage: false, sees_members: false, members: [], requests: [], mode: 'report' } });
    render(<ProjectQuotas project="team/a"/>);
    expect(await screen.findByText("Only the project's members see what others use.")).toBeInTheDocument();
    expect(screen.getByText(/only reports quotas for now/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Change|Ask/ })).not.toBeInTheDocument();
  });
});

describe('Admin → Storage quotas', () => {
  const admin = {
    mode: 'enforce', currency: 'USD', price_per_tb_month: null,
    server: { ...meter(900 * GB, null), monthly: null }, defaults: { project: null, user: { limit: 500 * GB }, member: null },
    rows: [{ id: 1, subject: 'user', scope: '', user_name: '*', place: 'server', limit: 500 * GB, default: true, about: 'each user, all projects together', note: '', updated_by: 'root', used: null }],
    projects: [{ project: 'team/a', bucket_used: 0, server: meter(300 * GB, null) }],
    users: [{ user_name: 'alice', ...meter(60 * GB, 500 * GB) }],
    requests: [{ id: 9, subject: 'project', scope: 'team/a', user_name: '', place: 'server', about: 'team/a', requested: 2000 * GB, status: 'pending', user: { user_name: 'carol' }, decided_by_owners: false },
      { id: 10, subject: 'member', scope: 'team/a', user_name: 'bob', place: 'server', about: 'bob in team/a', requested: GB, status: 'pending', user: { user_name: 'bob' }, decided_by_owners: true }],
  };

  it('sets the defaults and a project\'s limit, and decides only what is the admins\'', async () => {
    const fetch = mockApi({ 'GET /api/v1/admin/storage/quotas': admin, 'POST /api/v1/storage/quotas': {} });
    render(<AdminQuotas/>);
    expect(await screen.findByTestId('quota-default-user')).toHaveTextContent('500 GB');
    expect(screen.getByTestId('quota-default-project')).toHaveTextContent('No limit');
    // members' requests are their project's owners'
    expect(screen.getByTestId('quota-request-9')).toBeInTheDocument();
    expect(screen.queryByTestId('quota-request-10')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Change the default: Each project' }));
    let dialog = await screen.findByRole('form', { name: 'Default: each project' });
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Limit' }), { target: { value: '1' } });
    fireEvent.change(within(dialog).getByRole('combobox', { name: 'Limit: unit' }), { target: { value: 'TB' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas')).toEqual([{ subject: 'project', scope: '*', user_name: '', place: 'server', limit: 1000 * GB, note: '' }]));

    fireEvent.click(screen.getByRole('button', { name: 'Change the limit of team/a' }));
    dialog = await screen.findByRole('form', { name: 'Storage limit of the project' });
    fireEvent.click(within(dialog).getByRole('radio', { name: /No limit/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas').at(-1)).toEqual({ subject: 'project', scope: 'team/a', user_name: '', place: 'server', limit: null, note: '' }));
  });

  it('searches projects and people on the server: the lists have the biggest ones', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      const q = new URL(url, 'http://localhost').searchParams.get('q');
      return json(q === null ? admin : { ...admin, projects: q === 'cam' ? [{ project: 'small/camera', bucket_used: 0, server: meter(GB, null) }] : [], users: [] });
    });
    render(<AdminQuotas/>);
    const input = await screen.findByRole('textbox', { name: 'Search projects' });
    expect(screen.getByTestId('quota-project-row')).toHaveTextContent('team/a');
    fireEvent.change(input, { target: { value: 'c' } });
    fireEvent.change(input, { target: { value: ' cam' } });
    await waitFor(() => expect(screen.getByTestId('quota-project-row')).toHaveTextContent('small/camera'));
    // once admins stopped typing
    const asked = fetch.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname === '/api/v1/admin/storage/quotas');
    expect(asked.map(url => url.searchParams.get('q'))).toEqual([null, 'cam']);
    fireEvent.click(screen.getByRole('tab', { name: 'People' }));
    expect(screen.getByText('Nobody who stores something matches "cam".')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear the search' }));
    expect(await screen.findByTestId('quota-user-row')).toHaveTextContent('alice');
    // every limit is listed: nothing to search there
    fireEvent.click(screen.getByRole('tab', { name: /Every limit/ }));
    expect(screen.queryByRole('textbox', { name: /Search/ })).not.toBeInTheDocument();
  });

  it('adds a limit for a group of projects', async () => {
    const fetch = mockApi({ 'GET /api/v1/admin/storage/quotas': admin, 'POST /api/v1/storage/quotas': {} });
    render(<AdminQuotas/>);
    fireEvent.click(await screen.findByRole('tab', { name: /Every limit/ }));
    expect(screen.getByTestId('quota-row')).toHaveTextContent('each user, all projects together');
    const form = screen.getByRole('form', { name: 'Add a limit' });
    fireEvent.change(within(form).getByRole('combobox', { name: 'A limit for' }), { target: { value: 'group' } });
    fireEvent.change(within(form).getByRole('textbox', { name: 'Group' }), { target: { value: '/team/' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add…' }));
    const dialog = await screen.findByRole('form', { name: 'Add a storage limit' });
    expect(dialog).toHaveTextContent('the projects of team/, together');
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Limit' }), { target: { value: '5' } });
    fireEvent.change(within(dialog).getByRole('combobox', { name: 'Limit: unit' }), { target: { value: 'TB' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(bodies(fetch, '/api/v1/storage/quotas')).toEqual([{ subject: 'group', scope: 'team/', user_name: '', place: 'server', limit: 5000 * GB, note: '' }]));
  });
});
