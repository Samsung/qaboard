/**
 * Admin → Security: the security-relevant settings against what is recommended for exposed servers, links to the
 * settings, and "Apply", confirmed, through the settings' endpoint.
 * Run with: cd webapp && npm test -- security
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { matchAppRoute } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { Security, sortChecks } from '../Security';
import { Checklist } from '../Overview';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const admin = { is_logged: true, user_id: 1, user_name: 'root', full_name: 'Root', is_admin: true };

const check = props => ({
  kind: 'setting', severity: 'medium', why: 'Because.', docs: '/docs/backend-admin/security', source: 'default', env: null,
  default: null, recommended: null, recommended_text: null, ok: false, not_needed: null, note: null, can_apply: false,
  edited_in: null, error: null, ...props,
});

const initial = () => [
  check({ id: 'ingest_auth', key: 'ingest.auth', label: 'Authenticate results sent by qa', severity: 'high', current: 'token', recommended: 'token', ok: true, env: 'QABOARD_INGEST_AUTH' }),
  check({ id: 'require_sign_in', key: 'auth.require_sign_in', label: 'Require signing in', severity: 'high', current: false, recommended: true,
    source: 'env', env: 'QABOARD_LOGIN_REQUIRED', why: 'Off, anyone reads the public projects.' }),
  check({ id: 'default_visibility', key: 'projects.default_visibility', label: 'Default project visibility', severity: 'high', current: 'public',
    recommended: 'private', can_apply: true, env: 'QABOARD_DEFAULT_VISIBILITY', why: '"public" shows projects to anyone.' }),
  check({ id: 'runs_per_day', key: 'limits.runs_per_day', label: 'New runs per project and day', severity: 'medium', current: 0,
    recommended_text: 'Set a limit (0: none)' }),
  check({ id: 'captcha', key: 'auth.captcha', label: 'Captcha on sign-up', current: 'off', ok: true, not_needed: 'Local sign-up is off.', recommended_text: 'turnstile, hcaptcha or recaptcha, with its keys' }),
  check({ id: 'tuning_runner', kind: 'environment', key: 'QABOARD_TUNING_RUNNER', label: 'Runner of web app batches', severity: 'high', current: 'local',
    source: 'env', env: 'QABOARD_TUNING_RUNNER', recommended_text: 'Unset, kubernetes or lsf', note: 'Batches run in the server.' }),
  check({ id: 'sentry', kind: 'environment', key: 'SENTRY_DSN', label: 'Sentry', severity: 'low', ok: null, error: 'RuntimeError' }),
];
const summary = checks => {
  const to_review = checks.filter(c => c.ok === false);
  return { total: checks.length, to_review: to_review.length, by_severity: Object.fromEntries(['high', 'medium', 'low'].map(s => [s, to_review.filter(c => c.severity === s).length])) };
};

let checks;
beforeEach(() => { checks = initial(); });
afterEach(() => vi.restoreAllMocks());

const mockApi = () => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const method = init.method ?? 'GET';
  if (method === 'GET' && pathname === '/api/v1/admin/security')
    return json({ checks, summary: summary(checks), maintainers: { email: 'maintainers@example.com', subject: 'Hello', body: 'Hi' } });
  if (method === 'POST' && pathname === '/api/v1/admin/settings') {
    const [[key, value]] = Object.entries(JSON.parse(init.body));
    checks = checks.map(c => c.key === key ? { ...c, current: value, source: 'database', ok: true, can_apply: false } : c);
    return json({ settings: [], groups: [], server: [] });
  }
  return json({});
});
const posted = fetch => fetch.mock.calls
  .filter(([url, init]) => init?.method === 'POST' && url.startsWith('/api/v1/admin/settings'))
  .map(([, init]) => JSON.parse(init.body));

const renderPage = (siteConfig = undefined) => {
  act(() => history.replace('/admin/security'));
  return renderWithProviders(<HistoryRouter history={history}><Security me={admin}/></HistoryRouter>, { user: admin, siteConfig });
};


it('has its tab in the admin pages', () => {
  expect(matchAppRoute('/admin/security')?.match.params.section).toBe('security');
});

it('puts what to review first, highest severity first', () => {
  expect(sortChecks(initial()).map(c => c.id)).toEqual(['require_sign_in', 'default_visibility', 'tuning_runner', 'runs_per_day', 'sentry', 'ingest_auth', 'captcha']);
});

it('says the defaults suit trusted teams, and who can help', async () => {
  mockApi();
  renderPage();
  expect(await screen.findByText(/defaults suit trusted teams/)).toBeInTheDocument();
  const write = screen.getByRole('link', { name: "Ask QA-Board's maintainers for help" });
  expect(write.getAttribute('href')).toBe('mailto:maintainers@example.com?subject=Hello&body=Hi');
  expect(screen.getByText('4 to review')).toBeInTheDocument();
  // by severity, in tabs that count them
  const tabs = screen.getAllByRole('tab').map(tab => tab.textContent);
  expect(tabs).toEqual(['High3', 'Medium1', 'Low0', 'Not checked1', 'As recommended2']);
});

const openTab = name => fireEvent.click(screen.getByRole('tab', { name: new RegExp(`^${name}`) }));

it('shows each setting, where its value comes from, and links to it', async () => {
  mockApi();
  renderPage();
  const visibility = within(await screen.findByTestId('security-default_visibility'));
  expect(visibility.getByRole('link', { name: 'Default project visibility' })).toHaveAttribute('href', '/admin/settings?setting=projects.default_visibility');
  expect(visibility.getByText('public')).toBeInTheDocument();
  expect(visibility.getByText('private')).toBeInTheDocument();
  expect(visibility.getByText('Default')).toBeInTheDocument();
  expect(visibility.getByText(/To review · High/)).toBeInTheDocument();
  expect(visibility.getByRole('link', { name: /Docs/ }).getAttribute('href')).toMatch(/docs\/backend-admin\/security$/);

  // the environment sets it: no Apply, it says where to change it
  const sign_in = within(screen.getByTestId('security-require_sign_in'));
  expect(sign_in.getByText('Environment')).toBeInTheDocument();
  expect(sign_in.getByText(/Set by/)).toHaveTextContent('Set by QABOARD_LOGIN_REQUIRED');
  expect(sign_in.getByText('Off')).toBeInTheDocument();
  expect(sign_in.queryByRole('button', { name: /Apply/ })).not.toBeInTheDocument();

  // no single value to apply
  openTab('Medium');
  expect(history.location.pathname).toBe('/admin/security/medium');
  const limit = within(await screen.findByTestId('security-runs_per_day'));
  expect(limit.getByText('Set a limit (0: none)')).toBeInTheDocument();
  expect(limit.queryByRole('button', { name: /Apply/ })).not.toBeInTheDocument();

  // fine, or not needed on this server
  openTab('As recommended');
  expect(within(await screen.findByTestId('security-ingest_auth')).getByText('OK')).toBeInTheDocument();
  const captcha = within(screen.getByTestId('security-captcha'));
  expect(captcha.getByText('Not needed')).toBeInTheDocument();
  expect(captcha.getByText('Local sign-up is off.')).toBeInTheDocument();

  // the server's environment: not a setting of Admin → Settings
  openTab('High');
  const runner = within(await screen.findByTestId('security-tuning_runner'));
  expect(runner.queryByRole('link', { name: 'Runner of web app batches' })).not.toBeInTheDocument();
  expect(runner.getByRole('note')).toHaveTextContent('Batches run in the server.');
  openTab('Not checked');
  expect(within(await screen.findByTestId('security-sentry')).getByText("Couldn't check")).toBeInTheDocument();
  openTab('Low');
  expect(await screen.findByText('Nothing of low severity to review.')).toBeInTheDocument();
});

it('applies a recommended value once confirmed, with the settings endpoint', async () => {
  const fetch = mockApi();
  renderPage();
  const row = within(await screen.findByTestId('security-default_visibility'));
  fireEvent.click(row.getByRole('button', { name: 'Apply the recommended value of projects.default_visibility' }));
  const dialog = within(await screen.findByRole('alertdialog'));
  expect(dialog.getByText('"public" shows projects to anyone.')).toBeInTheDocument();
  // nothing is saved before it's confirmed
  expect(posted(fetch)).toEqual([]);
  fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
  expect(posted(fetch)).toEqual([]);

  fireEvent.click(row.getByRole('button', { name: 'Apply the recommended value of projects.default_visibility' }));
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Apply' }));
  await waitFor(() => expect(posted(fetch)).toEqual([{ 'projects.default_visibility': 'private' }]));
  // the review is read again: it's fine now
  await waitFor(() => expect(screen.queryByTestId('security-default_visibility')).not.toBeInTheDocument());
  expect(screen.getByText('3 to review')).toBeInTheDocument();
  openTab('As recommended');
  expect(within(await screen.findByTestId('security-default_visibility')).getByText('OK')).toBeInTheDocument();
});

it('links the overview item to the page', async () => {
  renderWithProviders(<HistoryRouter history={history}><Checklist checklist={[
    { id: 'security_review', ok: false, severity: 'info', title: '12 settings differ from the recommendations for exposed servers', detail: 'Review them in Admin → Security.' },
  ]}/></HistoryRouter>);
  expect(screen.getByRole('link', { name: /12 settings differ/ })).toHaveAttribute('href', '/admin/security');
});


it("highlights that users' files are served from the server's address, where people you don't know upload them", async () => {
  const files_host = check({ id: 'files_host', kind: 'environment', key: 'QABOARD_FILES_URL', label: "A host for users' files",
    current: "The web app's host", recommended_text: 'Hosts of their own, on another domain',
    docs: '/docs/backend-admin/security#users-files', note: 'Meanwhile, they are sandboxed.' });
  checks = [...initial(), files_host];
  mockApi();
  const { unmount } = renderPage();
  const callout = (await screen.findByText("People's files are served from this server's address")).closest('.bp6-callout');
  expect(within(callout).getByText(/hosts of their own, on another domain/)).toBeInTheDocument();
  // where people report them, until admins set it
  expect(within(callout).getByRole('link', { name: 'Support link' })).toHaveAttribute('href', expect.stringContaining('web.support_url'));
  expect(within(callout).getByRole('link', { name: 'How to set it up' })).toHaveAttribute('href', '/docs/backend-admin/security#users-files');
  unmount();
  const second = renderPage({ report_url: 'mailto:admins@example.com' });
  const set = (await screen.findByText("People's files are served from this server's address")).closest('.bp6-callout');
  expect(within(set).queryByRole('link', { name: 'Support link' })).toBeNull();
  expect(within(set).getByText(/with a link to report it/)).toBeInTheDocument();
  second.unmount();
  // a host on QA-Board's own domain: what the check says
  checks = [...initial(), { ...files_host, set: true, current: 'https://files.qaboard.example.com', note: 'On the same domain as QA-Board (example.com).' }];
  const third = renderPage();
  const same = (await screen.findByText("People's files need hosts on another domain")).closest('.bp6-callout');
  expect(within(same).getByText('On the same domain as QA-Board (example.com).')).toBeInTheDocument();
  third.unmount();
  // not where only people you let in upload files, nor with hosts of their own
  for (const fine of [{ ok: true, not_needed: 'New accounts wait for an admin.' }, { ok: true, set: true, current: 'https://qaboard-files.example.net' }]) {
    checks = [...initial(), { ...files_host, ...fine }];
    const page = renderPage();
    await screen.findByText(/defaults suit trusted teams/);
    expect(screen.queryByText("People's files are served from this server's address")).toBeNull();
    expect(screen.queryByText("People's files need hosts on another domain")).toBeNull();
    page.unmount();
  }
});
