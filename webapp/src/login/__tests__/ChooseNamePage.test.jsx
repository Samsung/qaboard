/**
 * /signup/choose-name: a first sign-in with GitHub, Google... chooses its user name.
 * Run with: cd webapp && npm test -- ChooseNamePage
 */
import { act, screen, fireEvent, waitFor } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { ChooseNamePage, userNameHint } from '../ChooseNamePage';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const pending = { provider: { id: 'google', name: 'Google', preset: 'google' }, suggestion: 'jane-doe-2', email: 'jane.doe@gmail.com', full_name: 'Jane Doe', next: '/device?code=WDJB-MJHT', expires_at: '2026-12-13T10:15:00Z' };
const taken = { 'jane-doe': { user_name: 'jane-doe', available: false, reason: 'user_name_taken', error: 'This user name is already taken: choose another one.' } };

const mockApi = ({ info = [pending, 200], create = () => [{ user_name: 'jane-doe-2', status: 'active', next: '/device?code=WDJB-MJHT' }, 200] } = {}) =>
  vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
    const { pathname, searchParams } = new URL(url, 'http://localhost');
    if (pathname === '/api/v1/auth/oidc/signup/check') {
      const name = searchParams.get('user_name');
      return json(taken[name] ?? { user_name: name, available: true });
    }
    if (pathname === '/api/v1/auth/oidc/signup' && init.method === 'POST') return json(...create(JSON.parse(init.body)));
    if (pathname === '/api/v1/auth/oidc/signup') return json(...info);
    return json({ is_authenticated: false });
  });

const render = () => {
  act(() => history.replace('/signup/choose-name'));
  return renderWithProviders(<HistoryRouter history={history}><ChooseNamePage/></HistoryRouter>, { siteConfig: {} });
};

afterEach(() => vi.restoreAllMocks());


test('says what the server would refuse, as people type', () => {
  expect(userNameHint('jane.doe@gmail.com')).toMatch(/can't have @/);
  expect(userNameHint('Jane Doe')).toMatch(/spaces/);
  expect(userNameHint('j\u0430ne')).toMatch(/only have letters/);
  expect(userNameHint('jane.doe')).toBe(null);
});

describe('ChooseNamePage', () => {
  it('suggests a name, checks the one typed, creates the account and goes back to the device page', async () => {
    const fetch = mockApi();
    render();
    const input = await screen.findByLabelText('User name');
    expect(input).toHaveValue('jane-doe-2');
    expect(screen.getByText(/You signed in with/)).toHaveTextContent('You signed in with Google as Jane Doe (jane.doe@gmail.com)');
    expect(await screen.findByText('Available. Your projects will be like jane-doe-2/my-project.')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'jane-doe' } });
    expect(await screen.findByText('This user name is already taken: choose another one.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create my account' })).toBeDisabled();
    fireEvent.change(input, { target: { value: 'jane.doe@gmail.com' } });
    expect(screen.getByText(/can't have @/)).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'jane-doe-2' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Create my account' }));
    await waitFor(() => expect(`${history.location.pathname}${history.location.search}`).toBe('/device?code=WDJB-MJHT'));
    const [, init] = fetch.mock.calls.find(([url, init]) => url === '/api/v1/auth/oidc/signup' && init?.method === 'POST');
    expect(JSON.parse(init.body)).toEqual({ user_name: 'jane-doe-2' });
  });

  it("shows the server's refusals: a name taken meanwhile under the field, limits above", async () => {
    let tries = 0;
    mockApi({ create: () => (tries += 1) === 1
      ? [{ error: 'This user name is already taken: choose another one.', reason: 'user_name_taken', field: 'user_name' }, 409]
      : [{ error: 'Too many accounts were created from your network today. Try again tomorrow, or ask an admin.', reason: 'rate_limited' }, 429] });
    render();
    fireEvent.click(await screen.findByRole('button', { name: 'Create my account' }));
    const message = await screen.findByText('This user name is already taken: choose another one.');
    expect(message.closest('.bp6-form-group')).toContainElement(screen.getByLabelText('User name'));
    fireEvent.change(screen.getByLabelText('User name'), { target: { value: 'jane-3' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Create my account' }));
    expect(await screen.findByText(/Too many accounts were created from your network today/)).toBeInTheDocument();
    expect(history.location.pathname).toBe('/signup/choose-name');
  });

  it('says to sign in again when the sign-in expired', async () => {
    mockApi({ info: [{ error: 'This sign-in took more than 15 minutes: sign in again.', reason: 'pending_signup_expired' }, 410] });
    render();
    expect(await screen.findByText('This sign-in took more than 15 minutes: sign in again.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
  });
});
