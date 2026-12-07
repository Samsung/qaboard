import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';

import { renderWithProviders } from '../../test-utils';
import { ServerStatusBanner, DISMISSED_KEY, bannerActive } from '../ServerStatusBanner';
import { http, isHandledMessage, errorMessage } from '../../api/http';
import { useServerStatus, classifyAnswer } from '../../serverStatus';

const json = (body, status = 200, headers = {}) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } }));
const html = (status) => Promise.resolve(new Response('<html><body>502 Bad Gateway</body></html>', { status, headers: { 'Content-Type': 'text/html' } }));

// What the backend or nginx answer (backend/backend/maintenance.py, services/nginx/): the contract they share
const unavailable = () => json({ error: "QA-Board can't reach its database right now.", reason: 'unavailable', retry_after: 30 }, 503, { 'Retry-After': '30' });
const maintenance = (message) => json({ error: 'QA-Board is in maintenance.', reason: 'maintenance', retry_after: 30, message }, 503, { 'Retry-After': '30' });
const read_only = (message) => json({ error: "QA-Board is read-only for maintenance: changes aren't saved.", reason: 'read_only', retry_after: 60, message }, 503);

// The server's answers by URL: `health` is what /api/v1/health answers, `api` the others
const server = ({ health, api }) => vi.spyOn(globalThis, 'fetch').mockImplementation(url => String(url).startsWith('/api/v1/health') ? health() : api(url));

afterEach(() => localStorage.removeItem(DISMISSED_KEY));


describe('announcements', () => {
  test('on every page, with links, closed until the text changes', async () => {
    const banner = { text: 'Maintenance on Saturday: [details](https://example.com/maintenance)', level: 'info', starts_at: null, ends_at: null };
    const { unmount } = renderWithProviders(<ServerStatusBanner/>, { siteConfig: { banner } });
    const shown = screen.getByTestId('server-status-banner');
    expect(within(shown).getByRole('link', { name: 'details' })).toHaveAttribute('href', 'https://example.com/maintenance');
    fireEvent.click(screen.getByRole('button', { name: 'Close this announcement' }));
    expect(screen.queryByTestId('server-status-banner')).toBeNull();
    unmount();
    // closed: still closed on the next page
    const again = renderWithProviders(<ServerStatusBanner/>, { siteConfig: { banner } });
    expect(screen.queryByTestId('server-status-banner')).toBeNull();
    again.unmount();
    // another text shows
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: { banner: { ...banner, text: 'Read-only on Sunday' } } });
    expect(screen.getByText('Read-only on Sunday')).toBeInTheDocument();
  });

  test("danger banners can't be closed", () => {
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: { banner: { text: 'Results of last week are being restored', level: 'danger' } } });
    expect(screen.getByText('Results of last week are being restored')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Close this announcement' })).toBeNull();
  });

  test('only between their start and their end: the config we keep may be minutes old', () => {
    const now = Date.parse('2026-12-24T09:00:00Z');
    expect(bannerActive({ text: 'x' }, now)).toBe(true);
    expect(bannerActive({ text: 'x', starts_at: '2026-12-24T08:00:00Z', ends_at: '2026-12-24T10:00:00Z' }, now)).toBe(true);
    expect(bannerActive({ text: 'x', ends_at: '2026-12-24T09:00:00Z' }, now)).toBe(false);
    expect(bannerActive({ text: 'x', starts_at: '2026-12-24T09:30:00Z' }, now)).toBe(false);
    expect(bannerActive({ text: '' }, now)).toBe(false);
    expect(bannerActive(null, now)).toBe(false);
  });

  test('nothing by default', () => {
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    expect(screen.queryByTestId('server-status-banner')).toBeNull();
  });
});


describe('read-only mode', () => {
  test('the config says it', () => {
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: { read_only: { message: 'Back at 10:00 UTC.' }, banner: { text: 'Hidden meanwhile' } } });
    const shown = screen.getByTestId('server-status-banner');
    expect(shown).toHaveTextContent("QA-Board is read-only for maintenance: you can look at results, but changes aren't saved. Back at 10:00 UTC.");
    expect(screen.queryByText('Hidden meanwhile')).toBeNull();
  });

  test("a refused change says it, and the action's error is the server's sentence", async () => {
    server({ health: () => json({ status: 'ok' }), api: url => url.startsWith('/api/v1/config') ? json({ read_only: { message: null } }) : read_only('Back at 10:00 UTC.') });
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    const error = await act(() => http.post('/api/v1/batch/redo/', {}).catch(e => e));
    expect(errorMessage(error)).toBe("QA-Board is read-only for maintenance: changes aren't saved.");
    // toasted: it's the answer to what people did
    expect(isHandledMessage(errorMessage(error))).toBe(false);
    expect(await screen.findByTestId('server-status-banner')).toHaveTextContent('read-only for maintenance');
  });
});


describe('QA-Board is down', () => {
  test("its database: one banner, retrying, gone once it's back", async () => {
    let up = false;
    const fetch = server({ health: () => up ? json({ status: 'ok' }) : unavailable(), api: () => up ? json([]) : unavailable() });
    const { queryClient } = renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const errors = await act(() => Promise.all([http.get('/api/v1/projects'), http.get('/api/v1/commits')].map(r => r.catch(e => e))));
    // pages keep their own error states; their toasts don't repeat the banner
    expect(errors.map(e => e.response.status)).toEqual([503, 503]);
    expect(isHandledMessage(`Could not load: ${errorMessage(errors[0])}`)).toBe(true);
    const banner = await screen.findByTestId('server-status-banner');
    expect(banner).toHaveTextContent("Can't reach QA-Board: QA-Board can't reach its database right now. Retrying…");
    expect(screen.getAllByTestId('server-status-banner')).toHaveLength(1);
    // back
    up = true;
    fireEvent.click(screen.getByRole('button', { name: 'Retry now' }));
    await waitFor(() => expect(screen.queryByTestId('server-status-banner')).toBeNull());
    expect(invalidate).toHaveBeenCalledWith();
    expect(isHandledMessage(errorMessage(errors[0]))).toBe(false);
    expect(fetch.mock.calls.filter(([url]) => url === '/api/v1/health').length).toBeGreaterThanOrEqual(2);
  });

  test("the admins' maintenance says so at once, with their message", async () => {
    server({ health: () => maintenance('Upgrading to the new version, back at 10:00 UTC.'), api: () => maintenance('Upgrading to the new version, back at 10:00 UTC.') });
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    await act(() => http.get('/api/v1/projects').catch(() => null));
    expect(await screen.findByTestId('server-status-banner')).toHaveTextContent('QA-Board is in maintenance: Upgrading to the new version, back at 10:00 UTC.');
  });

  test("proxies' pages and network errors", async () => {
    server({ health: () => Promise.reject(new TypeError('Failed to fetch')), api: () => html(502) });
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    await act(() => http.get('/api/v1/projects').catch(() => null));
    expect(await screen.findByTestId('server-status-banner')).toHaveTextContent("Can't reach QA-Board: QA-Board or the network isn't answering.");
  });

  test("one failed request isn't an outage when the health check answers", async () => {
    const fetch = server({ health: () => json({ status: 'ok' }), api: () => html(504) });
    renderWithProviders(<ServerStatusBanner/>, { siteConfig: {} });
    await act(() => http.get('/api/v1/slow').catch(() => null));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/health', expect.anything()));
    await act(() => Promise.resolve());
    expect(screen.queryByTestId('server-status-banner')).toBeNull();
    expect(useServerStatus.getState().outage).toBeNull();
  });
});


test("what the API refuses for other reasons isn't an outage", () => {
  expect(classifyAnswer(503, { error: 'busy making thumbnails', reason: 'busy' })).toBeNull();
  expect(classifyAnswer(500, 'Internal Server Error')).toBeNull();
  expect(classifyAnswer(503, '<html>')).toMatchObject({ kind: 'outage', reason: 'unreachable' });
  expect(classifyAnswer(503, { reason: 'read_only', message: 'm' })).toEqual({ kind: 'read_only', message: 'm' });
});
