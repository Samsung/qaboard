/**
 * Settings → Access tokens: the list with what users need to know, creating a token (its secret is shown once),
 * revoking one.
 * Run with: cd webapp && npm test -- settings
 */
import { MemoryRouter } from 'react-router';
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { DateTime } from 'luxon';

import { TokensTab } from '../TokensTab';
import { CliTab } from '../CliTab';
import { TokenStatusTags } from '../tokens';
import { expiryOptions } from '../CreateTokenDialog';
import { Time } from '../format';
import { renderWithProviders, code } from '../../test-utils';
import { copyWithToast } from '../../utils/clipboard';

vi.mock('../../utils/clipboard', () => ({ copyWithToast: vi.fn(), copyText: vi.fn() }));

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const in_days = days => DateTime.utc().plus({ days }).toISO();

const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice', is_admin: false };
const token = (props) => ({
  id: 1, name: 'ci-bot', kind: 'personal', prefix: 'qab_pat_Xk3f', scopes: ['read', 'ingest'], projects: [],
  created_at: in_days(-10), expires_at: in_days(80), idle_expiry_days: null, last_used_at: in_days(-1), last_used_ip: '10.0.0.7',
  revoked_at: null, status: 'active', data: {}, ...props,
});

// GET /api/v1/user/tokens answers `tokens`, POST creates `created`
const mockApi = ({ tokens = [], created, create_error } = {}) => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
  if (url === '/api/v1/user/tokens' && init?.method === 'POST')
    return create_error ? json(create_error, 400) : json(created, 201);
  if (url === '/api/v1/user/tokens') return json({ tokens });
  if (url.startsWith('/api/v1/user/tokens/') && init?.method === 'DELETE') return json({ ...tokens[0], status: 'revoked' });
  return json({});
});

afterEach(() => vi.restoreAllMocks());


describe('TokenStatusTags', () => {
  const tags = props => {
    const { container } = renderWithProviders(<TokenStatusTags token={token(props)}/>);
    return container.textContent;
  };
  it('says whether tokens can be used', () => {
    expect(tags({})).toBe('Active');
    expect(tags({ status: 'revoked', revoked_at: in_days(-1) })).toBe('Revoked');
    expect(tags({ status: 'expired', expires_at: in_days(-1) })).toBe('Expired');
    expect(tags({ status: 'idle_expired', idle_expiry_days: 180 })).toBe('Expired: unused');
  });
  it('warns before they expire, and about legacy tokens', () => {
    expect(tags({ expires_at: in_days(3.5) })).toBe('Expires in 3 days');
    expect(tags({ expires_at: in_days(0.5) })).toBe('Expires within a day');
    expect(tags({ kind: 'legacy', scopes: [], expires_at: null })).toBe('legacy: all scopesActive');
  });
});


describe('TokensTab', () => {
  it('lists tokens with their scopes, projects and last use', async () => {
    mockApi({ tokens: [
      token({ id: 1, projects: ['group/*'] }),
      token({ id: 2, name: 'old', kind: 'legacy', scopes: [], expires_at: null, last_used_at: null }),
      token({ id: 3, name: 'laptop', kind: 'cli', data: { hostname: 'host-12' } }),
      token({ id: 4, name: 'gone', status: 'revoked' }),
    ] });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>);
    const row = within(await screen.findByTestId('token-1'));
    expect(row.getByText('ci-bot')).toBeInTheDocument();
    expect(row.getByText('qab_pat_Xk3f…')).toBeInTheDocument();
    expect(row.getByText('ingest')).toBeInTheDocument();
    expect(row.getByText('group/*')).toBeInTheDocument();
    expect(row.getByText('from 10.0.0.7')).toBeInTheDocument();
    expect(within(screen.getByTestId('token-2')).getByText('Never used')).toBeInTheDocument();
    // a nudge to replace legacy tokens
    expect(screen.getByText('You have a legacy token')).toBeInTheDocument();
    // CLI logins are in their own tab, revoked tokens hidden until asked
    expect(screen.queryByTestId('token-3')).not.toBeInTheDocument();
    expect(screen.queryByTestId('token-4')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Show revoked and expired tokens (1)'));
    expect(within(screen.getByTestId('token-4')).getByText('Revoked')).toBeInTheDocument();
    expect(within(screen.getByTestId('token-4')).queryByRole('button', { name: /Revoke/ })).not.toBeInTheDocument();
  });

  it('says what tokens are for when there is none, with one button to create one', async () => {
    mockApi({ tokens: [] });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>);
    expect(await screen.findByText('No access tokens yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create a token' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New token' })).not.toBeInTheDocument();
  });

  it('adds projects with Enter, without creating the token, and keeps the secret on Escape', async () => {
    const secret = 'qab_pat_0123456789abcdefghijABCDEFGHIJ0123456789xyzXYZ';
    const fetch = mockApi({ tokens: [], created: { ...token({ id: 9, name: 'nightly', projects: ['group/*'] }), token: secret } });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Create a token' }));
    const dialog = within(await screen.findByRole('dialog'));
    // no placeholder that looks like a value
    expect(dialog.getByLabelText('Name')).not.toHaveAttribute('placeholder');
    // tokens can't have the manage scope (yet)
    expect(dialog.queryByRole('checkbox', { name: /Manage/ })).not.toBeInTheDocument();
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'nightly' } });
    const projects = dialog.getByLabelText(/Projects/);
    fireEvent.change(projects, { target: { value: 'group/*' } });
    // the browser would submit the form if Enter's default action wasn't prevented
    expect(fireEvent.keyDown(projects, { key: 'Enter' })).toBe(false);
    expect(document.querySelector('.bp6-tag-input .bp6-tag')).toHaveTextContent('group/*');
    expect(fireEvent.keyDown(projects, { key: 'Enter' })).toBe(false);
    expect(fetch.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);

    fireEvent.click(dialog.getByRole('button', { name: 'Create token' }));
    expect(await dialog.findByText('Copy your token now')).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(init.body).projects).toEqual(['group/*']);
    // a closing dialog keeps its content until its transition ends
    vi.useFakeTimers();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(screen.getByDisplayValue(secret)).toBeInTheDocument();
  });

  it("follows the server's token policy: its default lifetime, and its maximum", async () => {
    mockApi({ tokens: [] });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>, { siteConfig: { tokens: { default_lifetime_days: 180, max_lifetime_days: 365 } } });
    fireEvent.click(await screen.findByRole('button', { name: 'Create a token' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getAllByRole('radio').map(radio => radio.closest('label').textContent)).toEqual(['30 days', '90 days', '180 days', '1 year']);
    expect(dialog.getByRole('radio', { name: '180 days' })).toBeChecked();
    expect(dialog.queryByRole('radio', { name: 'No expiry' })).not.toBeInTheDocument();
  });

  it('creates a token and shows its secret once', async () => {
    const secret = 'qab_pat_0123456789abcdefghijABCDEFGHIJ0123456789xyzXYZ';
    const fetch = mockApi({ tokens: [], created: { ...token({ id: 9, name: 'nightly' }), token: secret } });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Create a token' }));
    const dialog = within(await screen.findByRole('dialog'));
    // only admins can give the admin scope
    expect(dialog.queryByText('Admin')).not.toBeInTheDocument();
    expect(dialog.getByRole('button', { name: 'Create token' })).toBeDisabled();
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: ' nightly ' } });
    fireEvent.click(dialog.getByRole('checkbox', { name: /Act/ }));
    fireEvent.click(dialog.getByRole('radio', { name: '1 year' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Create token' }));

    expect(await dialog.findByText('Copy your token now')).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([url, init]) => url === '/api/v1/user/tokens' && init?.method === 'POST');
    expect(JSON.parse(init.body)).toEqual({ name: 'nightly', scopes: ['read', 'ingest', 'act'], projects: [], expires_in_days: 365 });
    expect(dialog.getByDisplayValue(secret)).toBeInTheDocument();
    // qa needs the server too: CI jobs don't have a sign-in that says it
    expect(dialog.getByText(code(`export QABOARD_URL=${window.location.origin}\nexport QABOARD_TOKEN=${secret}`))).toBeInTheDocument();
    expect(dialog.getByText(code(`echo "$QABOARD_TOKEN" | qa auth login --with-token --server ${window.location.origin}`))).toBeInTheDocument();
    expect(dialog.getByText(/Authorization: Bearer/)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Copy' }));
    expect(copyWithToast).toHaveBeenCalledWith(secret, expect.anything());

    // once closed, the secret is gone
    fireEvent.click(dialog.getByRole('button', { name: 'I copied it, close' }));
    await waitFor(() => expect(screen.queryByDisplayValue(secret)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Create a token' }));
    const again = within(await screen.findByRole('dialog'));
    expect(again.getByRole('button', { name: 'Create token' })).toBeInTheDocument();
    expect(screen.queryByDisplayValue(secret)).not.toBeInTheDocument();
  });

  it("says why the server refused, e.g. tokens can't live forever", async () => {
    mockApi({ tokens: [], create_error: { error: 'Tokens expire after 365 days at most on this server.' } });
    renderWithProviders(<MemoryRouter><TokensTab user={{ ...alice, is_admin: true }}/></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Create a token' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByRole('checkbox', { name: /Admin/ })).toBeInTheDocument();
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'forever' } });
    fireEvent.click(dialog.getByRole('radio', { name: 'No expiry' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Create token' }));
    const alert = await dialog.findByRole('alert');
    expect(alert).toHaveTextContent('Tokens expire after 365 days at most on this server.');
    expect(alert).toHaveTextContent('Choose an expiry date and try again.');
  });

  it('revokes tokens after asking', async () => {
    const fetch = mockApi({ tokens: [token({ id: 7 })] });
    renderWithProviders(<MemoryRouter><TokensTab user={alice}/></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke ci-bot' }));
    const alert = within(await screen.findByRole('alertdialog'));
    expect(alert.getByText(/will stop working/)).toBeInTheDocument();
    fireEvent.click(alert.getByRole('button', { name: 'Revoke' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/user/tokens/7', expect.objectContaining({ method: 'DELETE' })));
  });
});


describe('CliTab', () => {
  it('lists CLI sign-ins by computer, with how to sign in', async () => {
    mockApi({ tokens: [token({ id: 1 }), token({ id: 3, name: 'qa CLI on host-12', kind: 'cli', data: { client: 'qa CLI on host-12', hostname: 'host-12' }, expires_at: null, idle_expiry_days: 180 })] });
    renderWithProviders(<MemoryRouter><CliTab/></MemoryRouter>);
    const row = within(await screen.findByTestId('token-3'));
    expect(row.getByText('host-12')).toBeInTheDocument();
    // the client, without repeating the computer
    expect(row.getByText(/^qa CLI ·/)).toBeInTheDocument();
    expect(row.queryByText(/qa CLI on host-12/)).not.toBeInTheDocument();
    expect(row.getByText('After 180 days unused')).toBeInTheDocument();
    expect(screen.queryByTestId('token-1')).not.toBeInTheDocument();
    // the server to sign in to: a new qa doesn't know it
    expect(screen.getByText(code(`qa auth login --server ${window.location.origin}`))).toBeInTheDocument();
    expect(screen.getByText('pip install --upgrade qaboard')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'access token' })).toHaveAttribute('href', '/settings/tokens');
  });
});


describe('expiryOptions', () => {
  const values = policy => expiryOptions(policy).options.map(option => option.value);
  it('offers the presets and no expiry, without a maximum', () => {
    expect(values({ default_lifetime_days: 90, max_lifetime_days: null })).toEqual(['30', '90', '365', 'never']);
    expect(expiryOptions({ default_lifetime_days: 90 }).initial).toBe('90');
    // servers that don't say
    expect(expiryOptions().initial).toBe('90');
  });
  it("offers the server's default, and nothing above its maximum", () => {
    expect(values({ default_lifetime_days: 14, max_lifetime_days: null })).toEqual(['14', '30', '90', '365', 'never']);
    expect(expiryOptions({ default_lifetime_days: 14 }).initial).toBe('14');
    expect(values({ default_lifetime_days: 30, max_lifetime_days: 60 })).toEqual(['30', '60']);
    expect(expiryOptions({ default_lifetime_days: 90, max_lifetime_days: 60 }).initial).toBe('60');
    expect(expiryOptions({ default_lifetime_days: 730 }).options.find(o => o.value === '730').label).toBe('2 years');
  });
});

test('dates of a few seconds ago say "just now"', () => {
  renderWithProviders(<Time iso={DateTime.utc().minus({ seconds: 2 }).toISO()}/>);
  expect(screen.getByText('just now')).toBeInTheDocument();
});

test('dates in a few seconds say so, in English, like those further away', () => {
  renderWithProviders(<>
    <Time iso={DateTime.utc().plus({ seconds: 30 }).toISO()}/>
    <Time iso={DateTime.utc().plus({ minutes: 14, seconds: 30 }).toISO()}/>
  </>);
  expect(screen.getByText('in a few seconds')).toBeInTheDocument();
  expect(screen.getByText('in 14 minutes')).toBeInTheDocument();
});
