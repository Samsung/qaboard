/**
 * A project's Admin → Storage page: bring your own bucket. Owners connect a bucket with a guided form (the policy to
 * copy, a connection test step by step); secrets are sent and never shown.
 * Run with: cd webapp && npm test -- projectAdmin/__tests__/storage
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history, RouteMatch, matchRoutes } from '../../routing/router';
import { routes } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { StoragePage } from '../StoragePage';
import { ProjectAdminPage } from '../ProjectAdminPage';
import { binary_size, scope_text } from '../storage/api';
import { body_of } from '../storage/Buckets';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

// Answers by "METHOD /path": the data, [data, status], or a function of the request returning [data, status]
const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : Array.isArray(answer) ? answer : [answer, 200];
  return json(data, status);
});
const calls = (fetch, method, path) => fetch.mock.calls.filter(([url, init]) => (init?.method ?? 'GET') === method && new URL(url, 'http://localhost').pathname === path);
const body = call => JSON.parse(call[1].body);

const project = 'group/repo';
const alice = { is_logged: true, user_id: 2, user_name: 'alice', full_name: 'Alice', is_admin: false };
const root = { is_logged: true, user_id: 1, user_name: 'root', full_name: 'Root', is_admin: true };

const api = '/api/v1/project/storage';
const secret = 'wJalrXUtnFEMI-SECRET';

const steps_ok = [
  { id: 'connect', label: 'Get credentials', ok: true },
  { id: 'write', label: 'Write a file with a signed URL, like `qa` does', ok: true },
  { id: 'read', label: 'Read part of it (Range)', ok: true },
  { id: 'list', label: 'List the files', ok: true },
  { id: 'delete', label: 'Delete it', ok: true },
];
const test_ok = { ok: true, at: '2026-11-30T10:00:00Z', steps: steps_ok };
const test_failed = { ok: false, at: '2026-11-30T10:00:00Z', steps: [
  steps_ok[0],
  { id: 'write', label: 'Write a file with a signed URL, like `qa` does', ok: false, error: 'HTTP 403: AccessDenied: Access Denied', hint: 'Allow s3:PutObject on arn:aws:s3:::team-results/qaboard/* for these credentials: copy the policy below.' },
] };
const policy = { Version: '2012-10-17', Statement: [{ Sid: 'QABoardFiles', Effect: 'Allow', Action: ['s3:PutObject', 's3:GetObject', 's3:DeleteObject'], Resource: 'arn:aws:s3:::team-results/qaboard/*' }] };

const bucket = props => ({
  id: 7, scope: project, url: 's3://team-results/qaboard/', enabled: true, provider: 'aws', bucket: 'team-results', prefix: 'qaboard/', region: 'eu-west-1',
  credentials: 'keys', access_key_id: 'AKIAEXAMPLEKEY', checksums: true, delete: true, has_secret: true,
  status: test_ok, created_by: 'alice', created_at: '2026-11-01T10:00:00Z', updated_at: '2026-11-01T10:00:00Z', runs: 12, policy,
  ...props,
});
const server = props => ({ policy: 'owners', endpoints: [], identity: null, inline_max: 1048576, max_object_size: 5 * 1024 ** 4, default_max_file_size: 5 * 1024 ** 3, index_files: ['log.txt'], redirect_min_bytes: 100 * 1024 ** 2, ...props });
const storage = props => ({ scope: project, can_manage: true, buckets: [], effective: null, uploads: { enabled: true, off_reason: null }, server: server(), ...props });
const connected = props => storage({ buckets: [bucket()], effective: { url: 's3://team-results/qaboard/', scope: project, inherited: false, inline_max: 1048576 }, ...props });

const renderAt = (pathname, ui, options) => {
  act(() => history.replace(pathname));
  const { route, match } = matchRoutes(routes, pathname);
  return { route, ...renderWithProviders(<HistoryRouter history={history}><RouteMatch match={match}>{ui}</RouteMatch></HistoryRouter>, options) };
};
const renderPage = (answers, options = { user: alice }) => {
  const fetch = mockApi(answers);
  return { fetch, ...renderAt(`/${project}/admin/storage`, <StoragePage/>, options) };
};

const openForm = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Connect a bucket' }));
  return within(await screen.findByRole('dialog'));
};
const type = (form, label, value) => fireEvent.change(form.getByLabelText(label), { target: { value } });
// Amazon S3, an access key: the least a form needs
const fill = form => {
  type(form, 'Bucket name', 'team-results');
  type(form, /Folder in the bucket/, 'qaboard');
  type(form, 'Region', 'eu-west-1');
  type(form, 'Access key id', 'AKIAEXAMPLEKEY');
  type(form, 'Secret access key', secret);
};

beforeEach(() => toaster.show.mockClear());
afterEach(() => vi.restoreAllMocks());


describe('helpers', () => {
  it('writes sizes like the server counts them', () => {
    expect(binary_size(1048576)).toBe('1 MiB');
    expect(binary_size(65536)).toBe('64 KiB');
    expect(binary_size(0)).toBe('0 bytes');
    expect(binary_size(1572864)).toBe('1.5 MiB');
  });

  it('names scopes', () => {
    expect(scope_text('*')).toBe('every project');
    expect(scope_text('team-a/')).toBe('the projects of team-a/');
    expect(scope_text('team-a/repo')).toBe('team-a/repo');
  });

  it("doesn't send a secret that wasn't typed: the server keeps its own", () => {
    const form = { provider: 'aws', endpoint: 'https://ignored.example.com', bucket: ' team-results ', prefix: 'qaboard', region: 'eu-west-1', credentials: 'keys', access_key_id: 'AKIA', secret_access_key: '', role_arn: '', checksums: true, delete: true, addressing: '' };
    const sent = body_of(project, form, bucket());
    expect(sent).not.toHaveProperty('secret_access_key');
    expect(sent).toMatchObject({ scope: project, id: 7, bucket: 'team-results', endpoint: '', access_key_id: 'AKIA' });
    expect(body_of(project, { ...form, credentials: 'role', role_arn: 'arn:aws:iam::123456789012:role/qaboard' }, null)).toMatchObject({ credentials: 'role', role_arn: 'arn:aws:iam::123456789012:role/qaboard' });
    expect(body_of(project, { ...form, credentials: 'role' }, null)).not.toHaveProperty('access_key_id');
  });
});


describe('the Storage page', () => {
  it('has its URL, next to the other Admin pages', async () => {
    mockApi({ [`GET ${api}`]: storage() });
    const { route } = renderAt(`/${project}/admin/storage`, <ProjectAdminPage/>, { user: alice });
    expect(route.name).toBe('project_admin');
    expect(await screen.findByRole('heading', { name: 'Storage' })).toBeInTheDocument();
    const tabs = within(screen.getByRole('navigation', { name: 'Project admin' }));
    expect(tabs.getByRole('link', { name: 'Storage' })).toHaveAttribute('aria-current', 'page');
    await waitFor(() => expect(document.title).toBe('Storage · repo'));
    // only `admin/storage` is the page
    expect(matchRoutes(routes, '/team/admin/storages').route.name).toBe('project');
  });

  it("says new runs go to the server's storage without a bucket, and what stays there anyway", async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: storage() }, { user: alice, siteConfig: { docs_root: '/qa/' } });
    const effective = await screen.findByRole('region', { name: "Where new files go" });
    expect(effective).toHaveTextContent("The QA-Board server's storage: no bucket is connected.");
    expect(calls(fetch, 'GET', api)[0][0]).toBe(`${api}?scope=${encodeURIComponent(project)}`);
    expect(screen.getByText(/The server keeps each run's log, metrics and the list of its/)).toHaveTextContent('and the files under 1 MiB;');
    expect(screen.getByRole('link', { name: 'Bring your own bucket docs' })).toHaveAttribute('href', '/qa/docs/storage/buckets');
    expect(screen.getByText('The project has no bucket of its own.')).toBeInTheDocument();
    const good_to_know = screen.getByRole('region', { name: 'Good to know' });
    expect(good_to_know).toHaveTextContent('The bucket needs no public access and no CORS settings.');
    expect(within(good_to_know).getByRole('link', { name: 'audit log' })).toHaveAttribute('href', `/${project}/admin/audit`);
  });

  it('shows the bucket that receives new runs, with its credentials but no secret', async () => {
    renderPage({ [`GET ${api}`]: connected({ buckets: [bucket({ secret_access_key: secret }), bucket({ id: 8, url: 's3://old/', bucket: 'old', prefix: '', enabled: false, runs: 3, status: test_failed, credentials: 'role', role_arn: 'arn:aws:iam::123456789012:role/qaboard', access_key_id: undefined })] }) });
    expect(await screen.findByRole('region', { name: "Where new files go" })).toHaveTextContent('s3://team-results/qaboard/');
    const [current, old] = within(screen.getByRole('list', { name: 'Buckets' })).getAllByRole('listitem').filter(item => item.getAttribute('aria-label'));
    expect(current).toHaveTextContent('Receives new runs');
    expect(current).toHaveTextContent('Amazon S3 · eu-west-1 · access key AKIAEXAMPLEKEY');
    expect(current).toHaveTextContent('The connection works');
    expect(old).toHaveTextContent('Kept to read 3 runs');
    expect(old).toHaveTextContent('role arn:aws:iam::123456789012:role/qaboard');
    expect(old).toHaveTextContent('The connection test failed');
    expect(old).toHaveTextContent('Allow s3:PutObject on arn:aws:s3:::team-results/qaboard/* for these credentials: copy the policy below.');
    expect(within(old).getByRole('button', { name: 'Send new runs here' })).toBeInTheDocument();
    // even if a server sent one
    expect(document.body).not.toHaveTextContent(secret);
  });

  it("says when the bucket is the group's or everyone's, set by admins", async () => {
    renderPage({ [`GET ${api}`]: storage({ effective: { url: 's3://shared/', scope: 'group/', inherited: true, inline_max: 65536 } }) });
    const effective = await screen.findByRole('region', { name: "Where new files go" });
    expect(effective).toHaveTextContent("s3://shared/: set for the projects of group/ by the server's administrators. The project can connect its own bucket, which wins.");
    expect(screen.getByText(/The server keeps each run's log/)).toHaveTextContent('files under 64 KiB;');
  });

  it("warns when the server doesn't accept uploads", async () => {
    renderPage({ [`GET ${api}`]: storage({ uploads: { enabled: false, off_reason: "QABOARD_UPLOAD_ROOT isn't set" } }) });
    expect(await screen.findByText("This server doesn't accept uploaded files")).toBeInTheDocument();
    expect(screen.getByText(/QABOARD_UPLOAD_ROOT isn't set\. Buckets have nothing to receive/)).toBeInTheDocument();
  });

  it('is read-only where only admins connect buckets', async () => {
    renderPage({ [`GET ${api}`]: connected({ can_manage: false, server: server({ policy: 'admins' }) }) });
    expect(await screen.findByText(/only its administrators connect buckets/)).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Buckets' })).toHaveTextContent('s3://team-results/qaboard/');
    expect(screen.queryByRole('button', { name: /Connect/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Disconnect/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Test/ })).not.toBeInTheDocument();
  });

  it('says when buckets are turned off', async () => {
    renderPage({ [`GET ${api}`]: storage({ server: server({ policy: 'off' }) }) }, { user: root });
    expect(await screen.findByText(/Buckets are turned off on this server/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Connect a bucket' })).not.toBeInTheDocument();
  });

  it("tells those who don't manage the project's access to ask an owner", async () => {
    renderPage({ [`GET ${api}`]: () => [{ error: 'Forbidden', reason: 'missing_role', required: 'owner', project }, 403] });
    expect(await screen.findByText('Owners only')).toBeInTheDocument();
    expect(screen.getByText(`You need the owner role on ${project}. Ask an owner, or request access.`)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'See who has which role' })).toHaveAttribute('href', `/${project}/access`);
  });

  it('says why it could not load', async () => {
    renderPage({ [`GET ${api}`]: () => [{ error: 'The database is away' }, 500] });
    expect(await screen.findByText("Could not load the project's storage")).toBeInTheDocument();
  });
});


describe('connecting a bucket', () => {
  it('shows the policy to copy, tests, then connects with what was typed', async () => {
    const { fetch } = renderPage({
      [`GET ${api}`]: storage(),
      [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy },
      [`POST ${api}`]: (url, init) => JSON.parse(init.body).dry_run
        ? [{ saved: false, test: test_ok }, 200]
        : [{ saved: true, test: test_ok, bucket: bucket(), ...connected() }, 200],
    });
    const form = await openForm();
    expect(form.getByRole('button', { name: 'Connect' })).toBeDisabled();
    expect(form.getByRole('button', { name: 'Test connection' })).toBeDisabled();
    expect(form.getByText(/The exact policy to copy in your cloud's console shows up here/)).toBeInTheDocument();
    fill(form);
    expect(form.getByLabelText('Secret access key')).toHaveAttribute('type', 'password');
    expect(form.getByLabelText('Secret access key')).toHaveAttribute('autocomplete', 'new-password');

    // the policy, asked without the keys
    const shown = await form.findByLabelText('Give these credentials exactly this policy');
    expect(JSON.parse(shown.textContent)).toEqual(policy);
    expect(form.getByRole('button', { name: 'Copy the policy' })).toBeInTheDocument();
    const preview = body(calls(fetch, 'POST', `${api}/preview`).at(-1));
    expect(preview).toEqual({ scope: project, provider: 'aws', bucket: 'team-results', prefix: 'qaboard', region: 'eu-west-1', endpoint: '', credentials: 'keys', delete: true });

    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    const result = await form.findByRole('status', { name: 'Connection test' });
    expect(result).toHaveTextContent('The connection works');
    expect(within(result).getAllByRole('listitem').map(item => item.textContent)).toEqual(steps_ok.map(step => step.label.replaceAll('`', '')));
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ dry_run: true, bucket: 'team-results' });
    // nothing is connected yet
    expect(screen.getByText('The project has no bucket of its own.')).toBeInTheDocument();

    fireEvent.click(form.getByRole('button', { name: 'Connect' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(body(calls(fetch, 'POST', api)[1])).toEqual({
      scope: project, provider: 'aws', bucket: 'team-results', prefix: 'qaboard', region: 'eu-west-1', endpoint: '', addressing: '',
      credentials: 'keys', access_key_id: 'AKIAEXAMPLEKEY', secret_access_key: secret, checksums: true, delete: true, redirect_downloads: false, purposes: ['runs'],
    });
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Connected s3://team-results/qaboard/: new runs go there' }));
    // the page shows it without asking again, and never the secret
    expect(await screen.findByRole('list', { name: 'Buckets' })).toHaveTextContent('s3://team-results/qaboard/');
    expect(calls(fetch, 'GET', api)).toHaveLength(1);
    expect(document.body).not.toHaveTextContent(secret);
  });

  it('shows the step that failed with what to fix, and saves nothing', async () => {
    const { fetch } = renderPage({
      [`GET ${api}`]: storage(),
      [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy },
      [`POST ${api}`]: () => [{ error: 'The connection test failed: nothing was saved.', reason: 'test_failed', saved: false, test: test_failed }, 422],
    });
    const form = await openForm();
    fill(form);
    fireEvent.click(form.getByRole('button', { name: 'Connect' }));
    const result = await form.findByRole('status', { name: 'Connection test' });
    expect(result).toHaveTextContent('The connection test failed');
    const [connect, write] = within(result).getAllByRole('listitem');
    expect(within(connect).getByLabelText('Passed')).toBeInTheDocument();
    expect(within(write).getByLabelText('Failed')).toBeInTheDocument();
    expect(write).toHaveTextContent('Allow s3:PutObject on arn:aws:s3:::team-results/qaboard/* for these credentials: copy the policy below.');
    expect(write).toHaveTextContent('HTTP 403: AccessDenied: Access Denied');
    expect(form.getByText('Nothing was saved:')).toBeInTheDocument();
    // the form stays, with what was typed
    expect(form.getByLabelText('Bucket name')).toHaveValue('team-results');
    expect(toaster.show).not.toHaveBeenCalled();
    expect(calls(fetch, 'GET', api)).toHaveLength(1);
    // a change forgets the result: it was about what was sent
    type(form, 'Region', 'eu-west-2');
    expect(form.queryByRole('status', { name: 'Connection test' })).not.toBeInTheDocument();
  });

  it('shows what the server refuses in the form', async () => {
    renderPage({
      [`GET ${api}`]: storage(),
      [`POST ${api}/preview`]: () => [{ error: 'Which AWS region is the bucket in? e.g. eu-west-1.', reason: 'invalid' }, 400],
      [`POST ${api}`]: () => [{ error: 's3://team-results/qaboard/ is already connected for group/repo: change it instead.', reason: 'exists' }, 409],
    });
    const form = await openForm();
    fill(form);
    // while the form isn't valid, the server says what is missing where the policy will be
    expect(await form.findByText('Which AWS region is the bucket in? e.g. eu-west-1.')).toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Connect' }));
    expect(await form.findByRole('alert')).toHaveTextContent('s3://team-results/qaboard/ is already connected for group/repo: change it instead.');
  });

  it('only offers the storages admins listed, and roles when the server has an identity', async () => {
    renderPage({ [`GET ${api}`]: storage() });
    const form = await openForm();
    expect(form.getByRole('radio', { name: 'Amazon S3' })).toBeChecked();
    expect(form.getByRole('radio', { name: 'Cloudflare R2' })).toBeDisabled();
    expect(form.getByRole('radio', { name: /S3-compatible/ })).toBeDisabled();
    expect(form.getByText(/ask them to list its endpoint in/)).toHaveTextContent('QABOARD_BUCKET_ENDPOINTS');
    expect(form.getByRole('radio', { name: /IAM role/ })).toBeDisabled();
    expect(form.getByText(/this server has no AWS identity to assume roles with/)).toBeInTheDocument();
    // admins only
    expect(form.queryByRole('radio', { name: "The server's own credentials" })).not.toBeInTheDocument();
  });

  it('selects an endpoint among the allowed ones for other storages', async () => {
    const { fetch } = renderPage({
      [`GET ${api}`]: storage({ server: server({ endpoints: ['https://minio.example.com', 'https://acct.r2.cloudflarestorage.com'] }) }),
      [`POST ${api}/preview`]: { url: 's3://team-results/', policy },
      [`POST ${api}`]: { saved: false, test: test_ok },
    });
    const form = await openForm();
    fireEvent.click(form.getByRole('radio', { name: 'Cloudflare R2' }));
    const endpoint = form.getByLabelText('Endpoint');
    expect(endpoint.tagName).toBe('SELECT');
    expect(within(endpoint).getAllByRole('option').map(option => option.value)).toEqual(['https://minio.example.com', 'https://acct.r2.cloudflarestorage.com']);
    fireEvent.change(endpoint, { target: { value: 'https://acct.r2.cloudflarestorage.com' } });
    // roles are AWS's
    expect(form.queryByRole('radio', { name: /IAM role/ })).not.toBeInTheDocument();
    type(form, 'Bucket name', 'team-results');
    type(form, 'Access key id', 'r2key');
    type(form, 'Secret access key', secret);
    expect(await form.findByText(/Object Read & Write/)).toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ dry_run: true, provider: 'r2', endpoint: 'https://acct.r2.cloudflarestorage.com', region: '', credentials: 'keys' });
  });

  it('lets any https endpoint be typed when admins allowed them all', async () => {
    renderPage({ [`GET ${api}`]: storage({ server: server({ endpoints: ['*'] }) }) });
    const form = await openForm();
    fireEvent.click(form.getByRole('radio', { name: /S3-compatible/ }));
    expect(form.getByLabelText('Endpoint').tagName).toBe('INPUT');
  });

  it("connects with a role: the trust policy and its external id, no secret", async () => {
    const trust_policy = { Version: '2012-10-17', Statement: [{ Effect: 'Allow', Principal: { AWS: 'arn:aws:iam::999:role/qaboard-server' }, Action: 'sts:AssumeRole', Condition: { StringEquals: { 'sts:ExternalId': 'qaboard-abc123' } } }] };
    const { fetch } = renderPage({
      [`GET ${api}`]: storage({ server: server({ identity: 'arn:aws:iam::999:role/qaboard-server' }) }),
      [`POST ${api}/preview`]: { url: 's3://team-results/', policy, trust_policy, external_id: 'qaboard-abc123' },
      [`POST ${api}`]: { saved: false, test: test_ok },
    }, { user: root });
    const form = await openForm();
    // admins can also use the server's own
    expect(form.getByRole('radio', { name: "The server's own credentials" })).toBeInTheDocument();
    fireEvent.click(form.getByRole('radio', { name: /IAM role/ }));
    expect(form.queryByLabelText('Secret access key')).not.toBeInTheDocument();
    type(form, 'Bucket name', 'team-results');
    type(form, 'Region', 'eu-west-1');
    type(form, 'Role ARN', 'arn:aws:iam::123456789012:role/qaboard');
    const trust = await form.findByLabelText('Trust policy of the role');
    expect(JSON.parse(trust.textContent)).toEqual(trust_policy);
    expect(form.getByText('qaboard-abc123')).toBeInTheDocument();
    expect(body(calls(fetch, 'POST', `${api}/preview`).at(-1))).toMatchObject({ credentials: 'role', role_arn: 'arn:aws:iam::123456789012:role/qaboard' });
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    const sent = body(calls(fetch, 'POST', api)[0]);
    expect(sent).toMatchObject({ credentials: 'role', role_arn: 'arn:aws:iam::123456789012:role/qaboard' });
    expect(sent).not.toHaveProperty('secret_access_key');
    expect(sent).not.toHaveProperty('access_key_id');
  });

  it('sends the advanced options', async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: storage(), [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy }, [`POST ${api}`]: { saved: false, test: test_ok } });
    const form = await openForm();
    fill(form);
    fireEvent.click(form.getByRole('button', { name: 'Advanced' }));
    fireEvent.click(form.getByLabelText('Check uploads with SHA-256'));
    fireEvent.click(form.getByLabelText('QA-Board deletes the files of deleted runs'));
    // off unless owners know their users reach the storage
    const redirects = form.getByLabelText('Large downloads come straight from the bucket');
    expect(redirects).not.toBeChecked();
    expect(form.getByText(/Files from 100 MiB that people download/)).toBeInTheDocument();
    fireEvent.click(redirects);
    // most files over the limit are there by mistake: 5 GiB unless owners choose more (files are sent in parts)
    const largest = form.getByLabelText('Largest file a run can keep');
    expect(within(largest).getAllByRole('option').map(option => option.textContent)).toEqual(['100 MiB', '500 MiB', '1 GiB', '2 GiB', '5 GiB (default)', '20 GiB', '50 GiB', '100 GiB', '500 GiB', '1 TiB']);
    expect(largest).toHaveValue(String(5 * 1024 ** 3));
    fireEvent.change(largest, { target: { value: String(1024 ** 3) } });
    fireEvent.change(form.getByLabelText('Addressing style'), { target: { value: 'path' } });
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ checksums: false, delete: false, redirect_downloads: true, max_file_size: 1024 ** 3, addressing: 'path' });
    // the policy follows: no DeleteObject to ask for
    await waitFor(() => expect(body(calls(fetch, 'POST', `${api}/preview`).at(-1))).toMatchObject({ delete: false }));
  });
});


describe('a connected bucket', () => {
  it('is edited without its secret: left empty, the server keeps it', async () => {
    const { fetch } = renderPage({
      [`GET ${api}`]: connected(),
      [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy },
      [`POST ${api}`]: { saved: true, test: test_ok, bucket: bucket({ region: 'eu-west-2' }), ...connected({ buckets: [bucket({ region: 'eu-west-2' })] }) },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Edit s3://team-results/qaboard/' }));
    const form = within(await screen.findByRole('dialog'));
    expect(form.getByLabelText('Bucket name')).toBeDisabled();
    expect(form.getByLabelText(/Folder in the bucket/)).toBeDisabled();
    expect(form.getByLabelText(/Folder in the bucket/)).toHaveValue('qaboard');
    expect(form.getByLabelText('Access key id')).toHaveValue('AKIAEXAMPLEKEY');
    const secret_input = form.getByLabelText('Secret access key');
    expect(secret_input).toHaveValue('');
    expect(secret_input).toHaveAttribute('placeholder', 'unchanged');
    type(form, 'Region', 'eu-west-2');
    fireEvent.click(form.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const sent = body(calls(fetch, 'POST', api)[0]);
    expect(sent).toMatchObject({ scope: project, id: 7, region: 'eu-west-2', access_key_id: 'AKIAEXAMPLEKEY' });
    expect(sent).not.toHaveProperty('secret_access_key');
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Saved s3://team-results/qaboard/' }));
    expect(await screen.findByText(/Amazon S3 · eu-west-2/)).toBeInTheDocument();
  });

  it('needs the secret again with another access key', async () => {
    renderPage({ [`GET ${api}`]: connected(), [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy } });
    fireEvent.click(await screen.findByRole('button', { name: 'Edit s3://team-results/qaboard/' }));
    const form = within(await screen.findByRole('dialog'));
    expect(form.getByRole('button', { name: 'Save' })).toBeEnabled();
    type(form, 'Access key id', 'AKIAOTHER');
    expect(form.getByLabelText('Secret access key')).not.toHaveAttribute('placeholder', 'unchanged');
    expect(form.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('is tested again, with the step that fails', async () => {
    const { fetch } = renderPage({
      [`GET ${api}`]: connected(),
      [`POST ${api}/7`]: { test: test_failed, ...connected({ buckets: [bucket({ status: test_failed })] }) },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Test s3://team-results/qaboard/' }));
    const result = await screen.findByRole('status', { name: 'Connection test' });
    expect(result).toHaveTextContent('HTTP 403: AccessDenied: Access Denied');
    expect(body(calls(fetch, 'POST', `${api}/7`)[0])).toEqual({ scope: project, test: true });
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'The connection test of s3://team-results/qaboard/ failed' }));
  });

  it('stops receiving new runs, and receives them again', async () => {
    const stopped = connected({ buckets: [bucket({ enabled: false })], effective: null });
    let answer = stopped;
    const { fetch } = renderPage({ [`GET ${api}`]: connected(), [`POST ${api}/7`]: () => [answer, 200] });
    fireEvent.click(await screen.findByRole('button', { name: 'Stop sending new runs here' }));
    expect(await screen.findByText('Kept to read 12 runs')).toBeInTheDocument();
    expect(body(calls(fetch, 'POST', `${api}/7`)[0])).toEqual({ scope: project, enabled: false });
    expect(screen.getByRole('region', { name: "Where new files go" })).toHaveTextContent("The QA-Board server's storage: no bucket receives new runs.");
    answer = connected();
    fireEvent.click(screen.getByRole('button', { name: 'Send new runs here' }));
    expect(await screen.findByText('Receives new runs')).toBeInTheDocument();
    expect(body(calls(fetch, 'POST', `${api}/7`)[1])).toEqual({ scope: project, enabled: true });
  });

  it('is disconnected after a confirmation that says its files stay', async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: connected({ buckets: [bucket({ runs: 0 })] }), [`DELETE ${api}/7`]: { status: 'OK', runs: 0, ...storage() } });
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect s3://team-results/qaboard/' }));
    const alert = within(await screen.findByRole('alertdialog'));
    expect(alert.getByText("QA-Board never deletes the bucket's files when disconnecting: they stay in your bucket.")).toBeInTheDocument();
    expect(calls(fetch, 'DELETE', `${api}/7`)).toHaveLength(0);
    fireEvent.click(alert.getByRole('button', { name: 'Disconnect' }));
    expect(await screen.findByText('The project has no bucket of its own.')).toBeInTheDocument();
    expect(calls(fetch, 'DELETE', `${api}/7`)[0][0]).toBe(`${api}/7?scope=${encodeURIComponent(project)}`);
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Disconnected s3://team-results/qaboard/: its files are still in the bucket' }));
  });

  it('asks again when runs have files there, then disconnects anyway', async () => {
    const has_runs = "12 runs have files in s3://team-results/qaboard/: QA-Board couldn't show them anymore. Stop sending new runs there instead, or remove it anyway.";
    const { fetch } = renderPage({
      [`GET ${api}`]: connected(),
      [`DELETE ${api}/7`]: url => new URL(url, 'http://localhost').searchParams.get('force') === '1'
        ? [{ status: 'OK', runs: 12, ...storage() }, 200]
        : [{ error: has_runs, reason: 'has_runs' }, 409],
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect s3://team-results/qaboard/' }));
    const alert = within(await screen.findByRole('alertdialog'));
    fireEvent.click(alert.getByRole('button', { name: 'Disconnect' }));
    expect(await alert.findByText(has_runs)).toBeInTheDocument();
    expect(alert.getByText(/QA-Board never deletes the bucket's files/)).toBeInTheDocument();
    // still connected
    expect(screen.getByRole('list', { name: 'Buckets' })).toHaveTextContent('s3://team-results/qaboard/');
    fireEvent.click(alert.getByRole('button', { name: 'Disconnect anyway' }));
    expect(await screen.findByText('The project has no bucket of its own.')).toBeInTheDocument();
    expect(calls(fetch, 'DELETE', `${api}/7`).map(([url]) => new URL(url, 'http://localhost').search)).toEqual([`?scope=${encodeURIComponent(project)}`, `?scope=${encodeURIComponent(project)}&force=1`]);
  });
});


describe('what a bucket is for', () => {
  it("is runs' files by default: connecting one never moves the artifacts", async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: storage(), [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy }, [`POST ${api}`]: { saved: false, test: test_ok } });
    const form = await openForm();
    const choice = form.getByRole('group', { name: 'What this bucket is for' });
    expect(within(choice).getAllByRole('checkbox').map(box => box.closest('label').textContent)).toEqual(["Runs' files", "Commits' artifacts", 'Exports', 'Inputs']);
    expect(within(choice).getByLabelText("Runs' files")).toBeChecked();
    // at least one
    expect(within(choice).getByLabelText("Runs' files")).toBeDisabled();
    expect(within(choice).getByLabelText("Commits' artifacts")).not.toBeChecked();
    expect(form.getByText(/Commits' artifacts stay where they are/)).toBeInTheDocument();
    fill(form);
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ purposes: ['runs'] });
  });

  it('connects a bucket of inputs apart: only read, never also where runs go', async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: storage(), [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy }, [`POST ${api}`]: { saved: false, test: test_ok } });
    const form = await openForm();
    fill(form);
    fireEvent.click(form.getByLabelText('Inputs'));
    // the box that was ticked doesn't stay: a dataset's bucket doesn't take the project's runs
    expect(form.getByLabelText("Runs' files")).not.toBeChecked();
    expect(form.getByLabelText('Inputs')).toBeChecked();
    expect(form.queryByLabelText('Largest file a run can keep')).not.toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ purposes: ['inputs'] });
    // and back
    fireEvent.click(form.getByLabelText("Commits' artifacts"));
    expect(form.getByLabelText('Inputs')).not.toBeChecked();
    expect(form.getByLabelText("Commits' artifacts")).toBeChecked();
  });

  it("connects a bucket for commits' artifacts, exports, or several", async () => {
    const { fetch } = renderPage({ [`GET ${api}`]: storage(), [`POST ${api}/preview`]: { url: 's3://team-results/qaboard/', policy }, [`POST ${api}`]: { saved: false, test: test_ok } });
    const form = await openForm();
    fill(form);
    fireEvent.click(form.getByLabelText("Commits' artifacts"));
    fireEvent.click(form.getByLabelText("Runs' files"));
    expect(form.getByText(/sends: the code and binaries batches started from QA-Board run/)).toBeInTheDocument();
    expect(form.getByText(/The manifests, qaboard.yaml and the batch files stay on the server/)).toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Advanced' }));
    expect(form.getByLabelText('QA-Board deletes the files of deleted artifacts')).toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await form.findByRole('status', { name: 'Connection test' });
    expect(body(calls(fetch, 'POST', api)[0])).toMatchObject({ purposes: ['artifacts'] });
    fireEvent.click(form.getByLabelText('Exports'));
    fireEvent.click(form.getByLabelText("Runs' files"));
    expect(form.getByText(/QA-Board writes in/)).toHaveTextContent('give them read access to exports/');
    // the export dialog offers it once the server's admins offer buckets (storage.export_destinations)
    expect(form.getByText(/This server doesn't offer exports to buckets/)).toHaveTextContent("the export dialog shows this bucket once its administrators add bucket to Export destinations (Admin → Settings → Storage).");
    // artifacts only, or with exports: nothing to say of runs
    expect(form.queryByText(/Commits' artifacts stay where they are/)).not.toBeInTheDocument();
    expect(form.getByLabelText('QA-Board deletes the files of deleted runs, artifacts and exports')).toBeInTheDocument();
    fireEvent.click(form.getByRole('button', { name: 'Test connection' }));
    await waitFor(() => expect(calls(fetch, 'POST', api)).toHaveLength(2));
    expect(body(calls(fetch, 'POST', api)[1])).toMatchObject({ purposes: ['runs', 'artifacts', 'exports'] });
  });

  it('is on the cards, and the page says where new artifacts go', async () => {
    renderPage({ [`GET ${api}`]: connected({
      buckets: [bucket(), bucket({ id: 8, url: 's3://team-artifacts/', bucket: 'team-artifacts', prefix: '', purposes: ['artifacts'], runs: 0, commits: 4 }),
        bucket({ id: 9, url: 's3://old/', bucket: 'old', prefix: '', purposes: ['artifacts'], enabled: false, runs: 0, commits: 1 })],
      effective_artifacts: { url: 's3://team-artifacts/', scope: project, inherited: false },
    }) });
    const where = await screen.findByRole('region', { name: 'Where new files go' });
    expect(where).toHaveTextContent("Runs' files: s3://team-results/qaboard/.");
    expect(where).toHaveTextContent("Commits' artifacts (qa save-artifacts): s3://team-artifacts/.");
    const [runs, artifacts, old] = within(screen.getByRole('list', { name: 'Buckets' })).getAllByRole('listitem').filter(item => item.getAttribute('aria-label'));
    expect(runs).toHaveTextContent("For: runs' files");
    expect(runs).toHaveTextContent('Receives new runs');
    expect(artifacts).toHaveTextContent("For: commits' artifacts");
    expect(artifacts).toHaveTextContent('Receives new artifacts');
    expect(artifacts).toHaveTextContent('artifacts of 4 commits');
    expect(within(artifacts).getByRole('button', { name: 'Stop sending new artifacts here' })).toBeInTheDocument();
    expect(old).toHaveTextContent('Kept to read the artifacts of 1 commit');
    expect(within(old).getByRole('button', { name: 'Send new artifacts here' })).toBeInTheDocument();
  });

  it('says where people can export, with a bucket for exports', async () => {
    const answers = { [`GET ${api}`]: connected({
      buckets: [bucket({ purposes: ['runs', 'exports'] })],
      effective_exports: { url: 's3://team-results/qaboard/', scope: project, inherited: false },
    }) };
    // the server's admins offer buckets (storage.export_destinations)
    renderPage(answers, { user: alice, siteConfig: { exports: { destinations: ['folder', 'bucket'] } } });
    const where = await screen.findByRole('region', { name: 'Where new files go' });
    expect(where).toHaveTextContent('Exports: people can choose s3://team-results/qaboard/.');
    const card = within(screen.getByRole('list', { name: 'Buckets' })).getAllByRole('listitem').find(item => item.getAttribute('aria-label'));
    expect(card).toHaveTextContent("For: runs' files and exports");
    expect(card).toHaveTextContent('Receives new runs and exports');
  });

  it("says a bucket for exports waits for the server's admins to offer buckets", async () => {
    renderPage({ [`GET ${api}`]: connected({
      buckets: [bucket({ purposes: ['runs', 'exports'] })],
      effective_exports: { url: 's3://team-results/qaboard/', scope: project, inherited: false },
    }) });
    const where = await screen.findByRole('region', { name: 'Where new files go' });
    expect(where).toHaveTextContent("Exports: s3://team-results/qaboard/ is for exports, but this server doesn't offer exports to buckets: its administrators turn them on in Admin → Settings → Storage (Export destinations). People export to folders.");
  });

  it('says artifacts stay on the server without a bucket for them', async () => {
    renderPage({ [`GET ${api}`]: connected() });
    expect(await screen.findByRole('region', { name: 'Where new files go' })).toHaveTextContent("Commits' artifacts (qa save-artifacts): The QA-Board server's storage: no bucket receives new artifacts.");
    // what servers offer by default where people open their folders
    expect(screen.getByRole('region', { name: 'Where new files go' })).toHaveTextContent('Exports: no bucket for exports. People export to folders.');
  });
});
