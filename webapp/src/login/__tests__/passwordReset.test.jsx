/**
 * "Forgot your password?" (backend/sign_in/password_reset.py): the sign-in page's link and form, and /reset-password.
 * Run with: cd webapp && npm test -- passwordReset
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { LoginPage } from '../LoginPage';
import { ResetPasswordPage } from '../ResetPasswordPage';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const anonymous_me = { is_authenticated: false, is_anonymous: true, is_active: false };
const local = { id: 'local', type: 'local', kind: 'password', name: 'QA-Board account', recommended: false, start_url: null };
const options = password_reset => ({ providers: [local], password_form: true, local_signup: false, auto_redirect: false, signup: null, password_reset, min_password_length: 8 });
const sent = "If an account matches, we emailed it a link to choose a new password.";

const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : [answer, 200];
  return json(data, status);
});
const bodyOf = (fetch, path) => JSON.parse(fetch.mock.calls.find(([url]) => url === path)[1].body);

const render = (Page, url) => {
  act(() => history.replace(url));
  return renderWithProviders(<HistoryRouter history={history}><Page/></HistoryRouter>, { siteConfig: {} });
};

afterEach(() => {
  vi.restoreAllMocks();
});


describe('the sign-in page', () => {
  it('emails a link, and says the same whatever the account', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options('email'),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/password-reset': { message: sent },
    });
    render(LoginPage, '/login');
    fireEvent.click(await screen.findByRole('button', { name: 'Forgot your password?' }));
    const form = within(screen.getByRole('form', { name: 'Reset your password' }));
    fireEvent.click(form.getByRole('button', { name: 'Email me a link' }));
    expect(await form.findByText('Enter your user name or your email.')).toBeInTheDocument();
    expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/password-reset')).toBe(false);

    fireEvent.change(form.getByLabelText('User name or email'), { target: { value: ' alice@example.com ' } });
    fireEvent.click(form.getByRole('button', { name: 'Email me a link' }));
    expect(await screen.findByText('Check your email')).toBeInTheDocument();
    expect(screen.getByText(sent)).toBeInTheDocument();
    expect(bodyOf(fetch, '/api/v1/user/auth/password-reset')).toEqual({ login: 'alice@example.com' });

    fireEvent.click(screen.getByRole('button', { name: 'Back to sign in' }));
    expect(await screen.findByRole('form', { name: 'Sign in with a user name and password' })).toBeInTheDocument();
  });

  it('shows the limits', async () => {
    mockApi({
      'GET /api/v1/auth/providers': options('email'),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/password-reset': () => [{ error: "Too many requests to reset passwords came from your network today.", reason: 'rate_limited' }, 429],
    });
    render(LoginPage, '/login');
    fireEvent.click(await screen.findByRole('button', { name: 'Forgot your password?' }));
    const form = within(screen.getByRole('form', { name: 'Reset your password' }));
    fireEvent.change(form.getByLabelText('User name or email'), { target: { value: 'alice' } });
    fireEvent.click(form.getByRole('button', { name: 'Email me a link' }));
    expect(await form.findByRole('alert')).toHaveTextContent('Too many requests');
  });

  it('says to ask an admin when the server cannot email links', async () => {
    mockApi({ 'GET /api/v1/auth/providers': options('admin'), 'GET /api/v1/user/me/': anonymous_me });
    render(LoginPage, '/login');
    expect(await screen.findByText('Forgot your password? Ask an admin for a new one.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Forgot your password?' })).toBeNull();
  });

  it('says nothing to directory accounts and older servers', async () => {
    mockApi({ 'GET /api/v1/auth/providers': options(undefined), 'GET /api/v1/user/me/': anonymous_me });
    render(LoginPage, '/login');
    expect(await screen.findByRole('form', { name: 'Sign in with a user name and password' })).toBeInTheDocument();
    expect(screen.queryByText(/Forgot your password/)).toBeNull();
  });
});


describe('/reset-password', () => {
  it('checks the link, enforces the password rules, then says to sign in', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options('email'),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/password-reset/check': { user_name: 'alice' },
      'POST /api/v1/user/auth/password-reset/confirm': { user_name: 'alice', signed_out: 2 },
    });
    render(ResetPasswordPage, '/reset-password?token=abc');
    const form = within(await screen.findByRole('form', { name: 'Choose a new password' }));
    expect(form.getByText('alice')).toBeInTheDocument();
    expect(bodyOf(fetch, '/api/v1/user/auth/password-reset/check')).toEqual({ token: 'abc' });
    expect(await form.findByText('At least 8 characters.')).toBeInTheDocument();
    const fill = (password, again) => {
      fireEvent.change(form.getByLabelText('New password'), { target: { value: password } });
      fireEvent.change(form.getByLabelText('New password, again'), { target: { value: again } });
      fireEvent.click(form.getByRole('button', { name: 'Change my password' }));
    };
    fill('short', 'short');
    expect(await form.findByText('Passwords need at least 8 characters.')).toBeInTheDocument();
    fill('a long password', 'a long passwore');
    expect(await form.findByText("The passwords don't match.")).toBeInTheDocument();
    expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/password-reset/confirm')).toBe(false);
    fill('a long password', 'a long password');
    expect(await screen.findByText('Your password is changed')).toBeInTheDocument();
    expect(screen.getByText(/We signed you out of every browser/)).toBeInTheDocument();
    expect(bodyOf(fetch, '/api/v1/user/auth/password-reset/confirm')).toEqual({ token: 'abc', password: 'a long password' });
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
  });

  it('shows the server password rules', async () => {
    mockApi({
      'GET /api/v1/auth/providers': options('email'),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/password-reset/check': { user_name: 'alice' },
      'POST /api/v1/user/auth/password-reset/confirm': () => [{ error: "This password is too long.", reason: 'password_invalid', field: 'password' }, 400],
    });
    render(ResetPasswordPage, '/reset-password?token=abc');
    const form = within(await screen.findByRole('form', { name: 'Choose a new password' }));
    fireEvent.change(form.getByLabelText('New password'), { target: { value: 'a long password' } });
    fireEvent.change(form.getByLabelText('New password, again'), { target: { value: 'a long password' } });
    fireEvent.click(form.getByRole('button', { name: 'Change my password' }));
    expect(await form.findByText('This password is too long.')).toBeInTheDocument();
  });

  it('explains links that expired or were used', async () => {
    mockApi({
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/password-reset/check': () => [{ error: "This link expired: links work for 1 hour.", reason: 'link_expired' }, 400],
    });
    render(ResetPasswordPage, '/reset-password?token=old');
    expect(await screen.findByText("This link doesn't work")).toBeInTheDocument();
    expect(screen.getByText(/This link expired/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ask for a new link' })).toHaveAttribute('href', '/login');
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull());
  });

  it('needs a token', async () => {
    mockApi({ 'GET /api/v1/user/me/': anonymous_me });
    render(ResetPasswordPage, '/reset-password');
    expect(await screen.findByText(/This link has no token/)).toBeInTheDocument();
  });
});
