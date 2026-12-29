/**
 * /device: users approve or deny the sign-ins `qa auth login` starts on their computers.
 * Run with: cd webapp && npm test -- DevicePage
 */
import { act, screen, fireEvent, waitFor } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { DevicePage, normalizeCode } from '../DevicePage';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice' };
// api/tokens.py serialize_device()
const request = { user_code: 'WDJB-MJHT', client_name: 'qa CLI on host-12', hostname: 'host-12', ip: '10.0.0.5', scopes: ['read', 'ingest', 'act'], created_at: '2026-10-20T10:00:00Z', expires_at: '2026-10-20T10:15:00Z', status: 'pending' };

const mockApi = ({ device = request, device_status = 200, answer = init => ({ status: JSON.parse(init.body).approve ? 'approved' : 'denied' }) } = {}) =>
  vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
    if (url.startsWith('/api/v1/auth/device') && init.method === 'POST') return json(answer(init));
    if (url.startsWith('/api/v1/auth/device')) return json(device_status === 200 ? device : { error: 'Not found' }, device_status);
    return json({ is_authenticated: false });
  });

const renderAt = (pathname, user) => {
  act(() => history.replace(pathname));
  return renderWithProviders(<HistoryRouter history={history}><DevicePage/></HistoryRouter>, { user, siteConfig: {} });
};

afterEach(() => vi.restoreAllMocks());


test('codes are read however users type them', () => {
  expect(normalizeCode('wdjb mjht')).toBe('WDJB-MJHT');
  expect(normalizeCode('WDJB-MJHT')).toBe('WDJB-MJHT');
  expect(normalizeCode(null)).toBe('');
});

describe('DevicePage', () => {
  it('shows who asks for what, and approves', async () => {
    const fetch = mockApi();
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText('Authorize qa CLI on host-12?')).toBeInTheDocument();
    expect(screen.getByText(/see projects and runs, save runs and redo, delete and tune runs/)).toBeInTheDocument();
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/auth/device?code=WDJB-MJHT');
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText("You're signed in")).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(init.body)).toEqual({ code: 'WDJB-MJHT', approve: true });
  });

  it('says what the admin scope allows, and only admins approve it', async () => {
    const admin_request = { ...request, scopes: ['read', 'ingest', 'act', 'admin'] };
    mockApi({ device: admin_request });
    const { unmount } = renderAt('/device?code=WDJB-MJHT', { ...alice, is_admin: true });
    expect(await screen.findByText('Admin access')).toBeInTheDocument();
    expect(screen.getByText(/change the server's settings, users and storage/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled();
    unmount();
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText(/only QA-Board admins can approve it/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled();
  });

  it('denies', async () => {
    const fetch = mockApi();
    renderAt('/device?code=WDJB-MJHT', alice);
    fireEvent.click(await screen.findByRole('button', { name: 'Deny' }));
    expect(await screen.findByText('Sign-in denied')).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(init.body)).toEqual({ code: 'WDJB-MJHT', approve: false });
  });

  it('asks for the code when the link has none', async () => {
    const fetch = mockApi();
    renderAt('/device', alice);
    fireEvent.change(await screen.findByLabelText('Code'), { target: { value: 'wdjbmjht' } });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText('Authorize qa CLI on host-12?')).toBeInTheDocument();
    expect(history.location.search).toBe('?code=WDJB-MJHT');
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/auth/device?code=WDJB-MJHT');
  });

  it('says when the code is unknown or expired', async () => {
    mockApi({ device_status: 404 });
    renderAt('/device?code=AAAA-BBBB', alice);
    expect(await screen.findByRole('alert')).toHaveTextContent("This code doesn't match any sign-in request.");
  });

  it('says when the request was already answered', async () => {
    mockApi({ device: { ...request, status: 'expired' } });
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText('This code expired')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  it("takes the new code qa shows once one expired, e.g. while they confirmed their email", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url === '/api/v1/auth/device?code=WDJB-MJHT') return json({ ...request, status: 'expired' });
      if (url === '/api/v1/auth/device?code=BCDF-GHJK') return json({ ...request, user_code: 'BCDF-GHJK' });
      return json({ is_authenticated: false });
    });
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText('This code expired')).toBeInTheDocument();
    expect(screen.getByText(/is still waiting in your terminal, it shows a new code/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Code'), { target: { value: 'bcdf-ghjk' } });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText('Authorize qa CLI on host-12?')).toBeInTheDocument();
    expect(history.location.search).toBe('?code=BCDF-GHJK');
  });

  it('says when the code expired while they read it', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => url.startsWith('/api/v1/auth/device') && init.method === 'POST'
      ? json({ error: 'This code expired: run `qa auth login` again to get a new one.', status: 'expired' }, 409)
      : url.startsWith('/api/v1/auth/device') ? json(request) : json({ is_authenticated: false }));
    renderAt('/device?code=WDJB-MJHT', alice);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(await screen.findByText('This code expired')).toBeInTheDocument();
    expect(screen.getByLabelText('Code')).toBeInTheDocument();
  });

  it('says when the sign-in was already approved, e.g. in another tab', async () => {
    // the server says "approved" once the CLI got its token
    mockApi({ device: { ...request, status: 'approved' } });
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText('This sign-in was already approved')).toBeInTheDocument();
    expect(screen.queryByText('This code expired')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Type another code' })).toBeInTheDocument();
  });

  it('shows the command as code, and its title once', async () => {
    mockApi();
    renderAt('/device', alice);
    expect(await screen.findByRole('heading', { name: 'Device sign-in' })).toBeInTheDocument();
    expect(screen.getAllByRole('heading')).toHaveLength(1);
    const command = screen.getAllByText('qa auth login');
    expect(command.every(element => element.tagName === 'CODE')).toBe(true);
  });

  it("tells pending accounts to come back once approved, with the code", async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/user/me')
      ? json({ is_authenticated: false, is_anonymous: true, is_active: false, reason: 'user_pending', error: "This account is waiting for an admin's approval.",
               pending: { user_name: 'carol', full_name: null, email: null, reviewers: [], request: null } })
      : json({}));
    renderAt('/device?code=WDJB-MJHT', undefined);
    expect(await screen.findByText('Your account is waiting for approval')).toBeInTheDocument();
    expect(screen.getByText(/Once your account is approved, come back here/)).toHaveTextContent('(code WDJB-MJHT)');
    expect(history.location.pathname).toBe('/device');
    expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/auth/device'))).toBe(false);
  });

  it('says when the code expires, in English', async () => {
    mockApi({ device: { ...request, created_at: new Date(Date.now() - 60_000).toISOString(), expires_at: new Date(Date.now() + 14.5 * 60_000).toISOString() } });
    renderAt('/device?code=WDJB-MJHT', alice);
    expect(await screen.findByText('in 14 minutes')).toBeInTheDocument();
    expect(screen.getByText('1 minute ago')).toBeInTheDocument();
  });

  it('sends signed-out users to the sign-in page, which comes back with the code', async () => {
    const fetch = mockApi();
    renderAt('/device?code=WDJB-MJHT', undefined);
    await waitFor(() => expect(history.location.pathname).toBe('/login'));
    expect(new URLSearchParams(history.location.search).get('next')).toBe('/device?code=WDJB-MJHT');
    expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/auth/device'))).toBe(false);
  });
});
