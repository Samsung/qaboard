/**
 * Admin → Storage → Buckets: every bucket on the server, and connecting one for a group or all projects.
 * Run with: cd webapp && npm test -- admin/__tests__/buckets
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { Buckets } from '../Buckets';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const admin = { is_logged: true, user_id: 1, user_name: 'root', full_name: 'Root', is_admin: true };

const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : Array.isArray(answer) ? answer : [answer, 200];
  return json(data, status);
});
const calls = (fetch, method, path) => fetch.mock.calls.filter(([url, init]) => (init?.method ?? 'GET') === method && new URL(url, 'http://localhost').pathname === path);
const body = call => JSON.parse(call[1].body);

const test_ok = { ok: true, at: '2026-11-30T10:00:00Z', steps: [{ id: 'connect', label: 'Get credentials', ok: true }] };
const test_failed = { ok: false, at: '2026-11-30T10:00:00Z', steps: [{ id: 'connect', label: 'Get credentials', ok: false, error: 'InvalidAccessKeyId', hint: 'Check the credentials.' }] };
const bucket = props => ({
  id: 1, scope: 'team-a/repo', url: 's3://team-a/qaboard/', enabled: true, provider: 'aws', bucket: 'team-a', prefix: 'qaboard/', region: 'eu-west-1',
  credentials: 'keys', access_key_id: 'AKIAEXAMPLEKEY', checksums: true, delete: true, inline_max: null, has_secret: true, status: test_ok, runs: 12,
  ...props,
});
const group = bucket({ id: 2, scope: 'team-b/', url: 's3://team-b/', bucket: 'team-b', prefix: '', enabled: false, runs: 3, status: test_failed });
const everyone = bucket({ id: 3, scope: '*', url: 's3://shared/', bucket: 'shared', prefix: '', runs: 0, status: null });
const server = { policy: 'owners', endpoints: ['https://minio.example.com'], identity: null, inline_max: 1048576 };
const listing = (props = {}) => ({ buckets: [bucket(), group, everyone], server, ...props });

const render = () => renderWithProviders(<HistoryRouter history={history}><Buckets/></HistoryRouter>, { user: admin });

afterEach(() => vi.restoreAllMocks());


describe('Admin → Storage → Buckets', () => {
  it("lists every bucket, with links to the projects' pages", async () => {
    mockApi({ 'GET /api/v1/admin/buckets': listing() });
    render();
    const table = await screen.findByRole('table', { name: 'Buckets' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent('team-a/repo');
    expect(rows[0]).toHaveTextContent('s3://team-a/qaboard/');
    expect(rows[0]).toHaveTextContent('Receives new runs');
    expect(within(rows[0]).getByRole('link', { name: 'Storage of team-a/repo' })).toHaveAttribute('href', '/team-a/repo/admin/storage');
    expect(rows[1]).toHaveTextContent('the projects of team-b/');
    expect(rows[1]).toHaveTextContent('Kept to read 3 runs');
    expect(rows[1]).toHaveTextContent('Test failed');
    expect(rows[2]).toHaveTextContent('every project');
    expect(rows[2]).toHaveTextContent('Not tested yet');
    expect(screen.getByText(/S3-compatible storages allowed/)).toHaveTextContent('https://minio.example.com');
    expect(document.body).not.toHaveTextContent('secret');
  });

  it('says when there is none', async () => {
    mockApi({ 'GET /api/v1/admin/buckets': listing({ buckets: [] }) });
    render();
    expect(await screen.findByText(/No bucket is connected/)).toBeInTheDocument();
  });

  it("is for admins", async () => {
    mockApi({ 'GET /api/v1/admin/buckets': () => [{ error: 'Only QA-Board admins can do this.', reason: 'not_admin' }, 403] });
    render();
    expect(await screen.findByText('Admins only')).toBeInTheDocument();
  });

  it('connects a bucket for a group', async () => {
    const fetch = mockApi({
      'GET /api/v1/admin/buckets': listing({ buckets: [] }),
      'POST /api/v1/project/storage/preview': { url: 's3://team-c/', policy: { Version: '2012-10-17', Statement: [] } },
      'POST /api/v1/project/storage': { saved: true, test: test_ok, bucket: bucket({ scope: 'team-c/', url: 's3://team-c/' }), scope: 'team-c/', can_manage: true, buckets: [], server },
    });
    render();
    fireEvent.click(await screen.findByRole('button', { name: 'Connect a bucket for a group or all projects…' }));
    const form = within(await screen.findByRole('dialog'));
    const type = (label, value) => fireEvent.change(form.getByLabelText(label), { target: { value } });
    type('Bucket name', 'team-c');
    type('Region', 'eu-west-1');
    // whose projects must be said
    fireEvent.click(form.getByRole('radio', { name: "The server's own credentials" }));
    expect(form.getByRole('button', { name: 'Connect' })).toBeDisabled();
    type('For the projects', 'team-c/');
    fireEvent.click(form.getByRole('button', { name: 'Connect' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const sent = body(calls(fetch, 'POST', '/api/v1/project/storage')[0]);
    expect(sent).toMatchObject({ scope: 'team-c/', provider: 'aws', bucket: 'team-c', region: 'eu-west-1', credentials: 'server' });
    expect(sent).not.toHaveProperty('secret_access_key');
    // the list is asked again
    await waitFor(() => expect(calls(fetch, 'GET', '/api/v1/admin/buckets').length).toBeGreaterThan(1));
  });

  it("manages a group's buckets in place", async () => {
    const fetch = mockApi({
      'GET /api/v1/admin/buckets': listing(),
      'GET /api/v1/project/storage': { scope: 'team-b/', can_manage: true, buckets: [group], effective: null, uploads: { enabled: true }, server },
    });
    render();
    fireEvent.click(await screen.findByRole('button', { name: 'Manage the buckets of the projects of team-b/' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByRole('button', { name: 'Edit s3://team-b/' })).toBeInTheDocument();
    expect(dialog.getByRole('button', { name: 'Send new runs here' })).toBeInTheDocument();
    expect(dialog.getByText('Check the credentials.')).toBeInTheDocument();
    expect(calls(fetch, 'GET', '/api/v1/project/storage')[0][0]).toBe(`/api/v1/project/storage?scope=${encodeURIComponent('team-b/')}`);
  });
});
