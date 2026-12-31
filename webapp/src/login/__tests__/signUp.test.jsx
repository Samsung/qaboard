/**
 * Local sign-up: the email to confirm (auth.signup_verify_email), the captcha (auth.captcha), and /verify-email.
 * Run with: cd webapp && npm test -- signUp
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { LoginPage } from '../LoginPage';
import { VerifyEmailPage } from '../VerifyEmailPage';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const anonymous_me = { is_authenticated: false, is_anonymous: true, is_active: false };
const local = { id: 'local', type: 'local', kind: 'password', name: 'QA-Board account', recommended: false, start_url: null };
const options = signup => ({ providers: [local], password_form: true, local_signup: true, auto_redirect: false, signup });

const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : [answer, 200];
  return json(data, status);
});

const render = (Page, url) => {
  act(() => history.replace(url));
  return renderWithProviders(<HistoryRouter history={history}><Page/></HistoryRouter>, { siteConfig: {} });
};

const openSignUp = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Create one' }));
  return within(screen.getByRole('form', { name: 'Create an account' }));
};
const fill = (form, values) => {
  for (const [label, value] of Object.entries(values))
    fireEvent.change(form.getByLabelText(label, { exact: false }), { target: { value } });
};

afterEach(() => {
  vi.restoreAllMocks();
  delete window.turnstile;
});


describe('sign-up', () => {
  it('signs in right away when emails are not confirmed', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': { id: 1, user_name: 'alice', status: 'active' },
      'POST /api/v1/user/auth/': { user_id: 1, user_name: 'alice', status: 'active' },
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    expect(form.getByLabelText(/^Email/)).not.toBeRequired();
    fill(form, { 'User name': ' alice ', Password: 'pw' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/signup/');
    expect(init.body.get('user_name')).toBe('alice');
    expect(init.body.has('captcha')).toBe(false);
  });

  it('asks for an email, then says to open the link, and sends it again', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: true, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': { id: 1, user_name: 'alice', email: 'alice@example.com', status: 'unverified' },
      'POST /api/v1/user/verify-email/resend': { email: 'alice@example.com' },
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    expect(form.getByText('We send you a link to confirm it.')).toBeInTheDocument();
    expect(form.getByLabelText('Email')).toBeRequired();
    fill(form, { 'User name': 'alice', Email: 'alice@example.com', Password: 'pw' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    expect(await screen.findByText('Confirm your email')).toBeInTheDocument();
    expect(screen.getByText('alice@example.com')).toBeInTheDocument();
    // not signed in
    expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Send the link again' }));
    expect(await screen.findByText(/We sent it again/)).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/verify-email/resend');
    expect(JSON.parse(init.body)).toEqual({ username: 'alice', password: 'pw' });
  });

  it("sends the page they sign up to see, that the emailed link comes back to (qa auth login's)", async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: true, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': { id: 1, user_name: 'alice', email: 'alice@example.com', status: 'unverified' },
      'POST /api/v1/user/verify-email/resend': { email: 'alice@example.com' },
    });
    render(LoginPage, `/login?next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
    const form = await openSignUp();
    fill(form, { 'User name': 'alice', Email: 'alice@example.com', Password: 'pw' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    expect(await screen.findByText('Confirm your email')).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/signup/');
    expect(init.body.get('next')).toBe('/device?code=WDJB-MJHT');
    fireEvent.click(screen.getByRole('button', { name: 'Send the link again' }));
    expect(await screen.findByText(/We sent it again/)).toBeInTheDocument();
    const [, resend] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/verify-email/resend');
    expect(JSON.parse(resend.body)).toEqual({ username: 'alice', password: 'pw', next: '/device?code=WDJB-MJHT' });
  });

  it('says how long passwords must be, and checks it before sending', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: null, min_password_length: 8 }),
      'GET /api/v1/user/me/': anonymous_me,
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    expect(form.getByText('At least 8 characters.')).toBeInTheDocument();
    fill(form, { 'User name': 'alice', Password: 'short' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    expect(await form.findByText('Passwords need at least 8 characters.')).toBeInTheDocument();
    expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/signup/')).toBe(false);
  });

  it("shows the server's refusals next to their field", async () => {
    mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': () => [{ error: "This server doesn't accept new accounts with this email. Use another email, or ask an admin.", reason: 'email_blocked', field: 'email' }, 400],
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    fill(form, { 'User name': 'alice', Email: 'alice@blocked.example', Password: 'a long password' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    const message = await form.findByText(/doesn't accept new accounts with this email/);
    // under the email field, not above the form
    expect(message.closest('.bp6-form-group')).toContainElement(form.getByLabelText(/^Email/));
  });

  it('opens on the form with ?signup=1, titled for it, and refuses user names with spaces before sending', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
    });
    render(LoginPage, '/login?signup=1');
    const form = within(await screen.findByRole('form', { name: 'Create an account' }));
    expect(screen.getByRole('heading', { level: 1, name: 'Create your QA-Board account' })).toBeInTheDocument();
    fill(form, { 'User name': 'Jane Doe', Password: 'a long password' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    const message = await form.findByText(/User names can't have spaces/);
    expect(message.closest('.bp6-form-group')).toContainElement(form.getByLabelText('User name'));
    expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/signup/')).toBe(false);
    // back to signing in: the title follows
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in to QA-Board' })).toBeInTheDocument();
  });

  it('says when too many accounts were created from the same network', async () => {
    mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': () => [{ error: 'Too many accounts were created from your network today. Try again tomorrow, or ask an admin.', reason: 'rate_limited', retry_after: 3600 }, 429],
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    fill(form, { 'User name': 'alice', Password: 'a long password' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    expect(await form.findByRole('alert')).toHaveTextContent(/Too many accounts were created from your network today/);
  });

  it('shows the captcha, sends its answer, and a new one after an error', async () => {
    let widgets = 0;
    window.turnstile = { render: vi.fn((element, { callback }) => { widgets += 1; callback(`answer-${widgets}`); }) };
    let tries = 0;
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: false, captcha: { provider: 'turnstile', site_key: 'site-key', script: 'https://challenges.cloudflare.com/turnstile/v0/api.js' } }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/signup/': () => (tries += 1) === 1
        ? [{ error: 'This user name is already taken: choose another one.', reason: 'user_name_taken', field: 'user_name' }, 409]
        : [{ id: 1, user_name: 'alice2', status: 'active' }, 200],
      'POST /api/v1/user/auth/': { user_id: 1, user_name: 'alice2', status: 'active' },
    });
    render(LoginPage, '/login');
    const form = await openSignUp();
    await waitFor(() => expect(window.turnstile.render).toHaveBeenCalledWith(form.getByTestId('captcha'), expect.objectContaining({ sitekey: 'site-key' })));
    fill(form, { 'User name': 'alice', Password: 'pw' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    const taken = await screen.findByText('This user name is already taken: choose another one.');
    // under the user name, not above the form
    expect(taken.closest('.bp6-form-group')).toContainElement(form.getByLabelText('User name'));
    // answers are good once
    await waitFor(() => expect(window.turnstile.render).toHaveBeenCalledTimes(2));
    fill(form, { 'User name': 'alice2' });
    fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/')).toBe(true));
    const answers = fetch.mock.calls.filter(([url]) => url === '/api/v1/user/signup/').map(([, init]) => init.body.get('captcha'));
    expect(answers).toEqual(['answer-1', 'answer-2']);
  });
});


describe('waiting for the email to be confirmed', () => {
  it('continues by itself to the page they signed up to see, once the email is confirmed (e.g. on a phone)', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let confirmed = false;
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: true, captcha: null }),
      'GET /api/v1/user/me/': () => [confirmed ? { is_authenticated: true, user_id: 1, user_name: 'alice' } : anonymous_me, 200],
      'POST /api/v1/user/signup/': { id: 1, user_name: 'alice', email: 'alice@example.com', status: 'unverified' },
      'POST /api/v1/user/signup/continue': () => [confirmed ? { signed_in: true, status: 'active', user_id: 1, user_name: 'alice' } : { signed_in: false, status: 'unverified' }, 200],
    });
    try {
      render(LoginPage, `/login?next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
      const form = await openSignUp();
      fill(form, { 'User name': 'alice', Email: 'alice@example.com', Password: 'pw' });
      fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
      expect(await screen.findByText(/this page continues by itself once your email is confirmed/)).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(4500));
      expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/signup/continue')).toBe(true);
      expect(history.location.pathname).toBe('/login');
      confirmed = true;
      await act(() => vi.advanceTimersByTimeAsync(4500));
      await waitFor(() => expect(`${history.location.pathname}${history.location.search}`).toBe('/device?code=WDJB-MJHT'));
      // never the password again
      expect(fetch.mock.calls.some(([url]) => url === '/api/v1/user/auth/')).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('goes on too when another tab of this browser opened the link, and signed in', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let confirmed = false;
    mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: true, captcha: null }),
      'GET /api/v1/user/me/': () => [confirmed ? { is_authenticated: true, user_id: 1, user_name: 'alice' } : anonymous_me, 200],
      'POST /api/v1/user/signup/': { id: 1, user_name: 'alice', email: 'alice@example.com', status: 'unverified' },
      'POST /api/v1/user/signup/continue': () => confirmed ? [{ error: 'This browser has no sign-up waiting for its email: sign in.', reason: 'no_signup' }, 404] : [{ signed_in: false, status: 'unverified' }, 200],
    });
    try {
      render(LoginPage, `/login?next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
      const form = await openSignUp();
      fill(form, { 'User name': 'alice', Email: 'alice@example.com', Password: 'pw' });
      fireEvent.click(form.getByRole('button', { name: 'Create the account' }));
      expect(await screen.findByText(/this page continues by itself/)).toBeInTheDocument();
      confirmed = true;
      await act(() => vi.advanceTimersByTimeAsync(4500));
      await waitFor(() => expect(`${history.location.pathname}${history.location.search}`).toBe('/device?code=WDJB-MJHT'));
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers GitHub and Google next to the form, back to the same page', async () => {
    const github = { id: 'github', type: 'oidc', kind: 'redirect', name: 'GitHub', preset: 'github', start_url: `/api/v1/auth/oidc/github/start?next=${encodeURIComponent('/device?code=WDJB-MJHT')}` };
    mockApi({
      'GET /api/v1/auth/providers': { ...options({ verify_email: true, captcha: null }), providers: [github, local] },
      'GET /api/v1/user/me/': anonymous_me,
    });
    render(LoginPage, `/login?signup=1&next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
    expect(await screen.findByRole('form', { name: 'Create an account' })).toBeInTheDocument();
    expect(screen.getByTestId('provider-github')).toHaveAttribute('href', github.start_url);
    expect(screen.getByText('or create one with a password')).toBeInTheDocument();
  });
});


describe('signing in before confirming the email', () => {
  it('says where the link went, and sends it again', async () => {
    const fetch = mockApi({
      'GET /api/v1/auth/providers': options({ verify_email: true, captcha: null }),
      'GET /api/v1/user/me/': anonymous_me,
      'POST /api/v1/user/auth/': () => [{ error: 'Confirm your email first: open the link we emailed you.', reason: 'email_unverified', email: 'alice@example.com' }, 403],
      'POST /api/v1/user/verify-email/resend': () => [{ error: 'We just sent it: check your spam folder, or try again in a few minutes.', reason: 'rate_limited' }, 429],
    });
    render(LoginPage, '/login');
    const form = within(await screen.findByRole('form', { name: 'Sign in with a user name and password' }));
    fill(form, { 'User name': 'alice', Password: 'pw' });
    fireEvent.click(form.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Confirm your email')).toBeInTheDocument();
    expect(screen.getByText('alice@example.com')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Send the link again' }));
    expect(await screen.findByText(/We just sent it/)).toBeInTheDocument();
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/verify-email/resend');
    expect(JSON.parse(init.body)).toEqual({ username: 'alice', password: 'pw' });
  });
});


describe('/verify-email', () => {
  it('confirms the email with the token, then offers to sign in (another device than the one that signed up)', async () => {
    const fetch = mockApi({ 'POST /api/v1/user/verify-email': { user_name: 'alice', status: 'active', signed_in: false } });
    render(VerifyEmailPage, '/verify-email?token=abc.def');
    expect(await screen.findByText('Your email is confirmed')).toBeInTheDocument();
    expect(screen.getByText(/If you signed up on another device or browser, go back to it: it continues by itself/)).toBeInTheDocument();
    expect(screen.getByText('alice')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/user/verify-email');
    expect(JSON.parse(init.body)).toEqual({ token: 'abc.def' });
  });

  it('signs in to the page they signed up to see', async () => {
    mockApi({ 'POST /api/v1/user/verify-email': { user_name: 'alice', status: 'active' } });
    render(VerifyEmailPage, `/verify-email?token=abc.def&next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
    expect(await screen.findByText('Your email is confirmed')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', `/login?next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
  });

  it('goes on to the page they signed up to see, signed in, in the browser that signed up', async () => {
    let me = anonymous_me;
    mockApi({
      'POST /api/v1/user/verify-email': () => { me = { is_authenticated: true, user_id: 1, user_name: 'alice' }; return [{ user_name: 'alice', status: 'active', signed_in: true }, 200]; },
      'GET /api/v1/user/me/': () => [me, 200],
    });
    render(VerifyEmailPage, `/verify-email?token=abc.def&next=${encodeURIComponent('/device?code=WDJB-MJHT')}`);
    await waitFor(() => expect(`${history.location.pathname}${history.location.search}`).toBe('/device?code=WDJB-MJHT'));
  });

  it('goes home, signed in, without a page to go back to', async () => {
    mockApi({ 'POST /api/v1/user/verify-email': { user_name: 'alice', status: 'active', signed_in: true } });
    render(VerifyEmailPage, '/verify-email?token=abc.def');
    await waitFor(() => expect(history.location.pathname).toBe('/'));
  });

  it('never signs in to another website', async () => {
    mockApi({ 'POST /api/v1/user/verify-email': { user_name: 'alice', status: 'active' } });
    render(VerifyEmailPage, `/verify-email?token=abc.def&next=${encodeURIComponent('//evil.example/x')}`);
    expect(await screen.findByText('Your email is confirmed')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
  });

  it('says when an admin still needs to approve the account', async () => {
    mockApi({ 'POST /api/v1/user/verify-email': { user_name: 'alice', status: 'pending' } });
    render(VerifyEmailPage, '/verify-email?token=abc.def');
    expect(await screen.findByText(/An admin still needs to approve your account/)).toBeInTheDocument();
  });

  it("says why the link doesn't work", async () => {
    mockApi({ 'POST /api/v1/user/verify-email': () => [{ error: 'This link expired: sign in with your user name and password to get a new one.', reason: 'link_expired' }, 400] });
    render(VerifyEmailPage, '/verify-email?token=abc.def');
    expect(await screen.findByText(/This link expired/)).toBeInTheDocument();
  });

  it('says when the link has no token', async () => {
    const fetch = mockApi({});
    render(VerifyEmailPage, '/verify-email');
    expect(await screen.findByText(/This link has no token/)).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalledWith('/api/v1/user/verify-email', expect.anything());
  });
});
