/**
 * The project's Secrets page: developers see the names of the secrets its integrations use, owners add, change and
 * remove them. Values are sent, never shown.
 * Run with: cd webapp && npm test -- projectAdmin/__tests__/secrets
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history, RouteMatch, matchRoutes } from '../../routing/router';
import { routes } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { SecretsPage } from '../SecretsPage';
import { scopes_of, parse_hosts } from '../secrets';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const mockApi = answers => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = answers[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : [answer, 200];
  return json(data, status);
});
const calls = (fetch, method, path) => fetch.mock.calls.filter(([url, init]) => (init?.method ?? 'GET') === method && url.startsWith(path));

const project = 'group/repo';
const alice = { is_logged: true, user_id: 2, user_name: 'alice', full_name: 'Alice', is_admin: false };
const api = '/api/v1/project/secrets';
const secret = props => ({
  name: 'BENCH_TOKEN', scope: project, hosts: ['bench.example.com'], note: 'The bench API', inherited: false, overridden: false, can_manage: true,
  created_at: '2026-12-01T10:00:00Z', created_by: 'alice', updated_at: '2026-12-01T10:00:00Z', updated_by: 'alice',
  last_used_at: null, last_used_by: null, ...props,
});

const renderPage = answers => {
  const fetch = mockApi(answers);
  const pathname = `/${project}/admin/secrets`;
  act(() => history.replace(pathname));
  const { match } = matchRoutes(routes, pathname);
  renderWithProviders(<HistoryRouter history={history}><RouteMatch match={match}><SecretsPage/></RouteMatch></HistoryRouter>, { user: alice });
  return fetch;
};

beforeEach(() => toaster.show.mockClear());
afterEach(() => vi.restoreAllMocks());

test("developers see the secrets' names and hosts, not how to change them", async () => {
  renderPage({ [`GET ${api}`]: { project, can_manage: false, secrets: [secret(), secret({ name: 'JENKINS_JOB', scope: 'group', inherited: true, hosts: ['jenkins.example.com'], can_manage: false })].map(s => ({ ...s, can_manage: false })) } });
  const table = await screen.findByRole('table', { name: 'Secrets' });
  expect(within(table).getByText('BENCH_TOKEN')).toBeInTheDocument();
  expect(within(table).getByText('bench.example.com')).toBeInTheDocument();
  expect(within(table).getByText('group/')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add a secret' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Change/ })).not.toBeInTheDocument();
});

test("viewers are told who sees them", async () => {
  renderPage({ [`GET ${api}`]: () => [{ error: "You need the developer role on group/repo", reason: "missing_role" }, 403] });
  expect(await screen.findByText('Developers and owners only')).toBeInTheDocument();
});

test("owners add a secret, sent once and never shown", async () => {
  let listed = [];
  const fetch = renderPage({
    [`GET ${api}`]: () => [{ project, can_manage: true, secrets: listed }, 200],
    [`PUT ${api}`]: (url, init) => {
      const sent = JSON.parse(init.body);
      listed = [secret({ name: sent.name, hosts: sent.hosts, note: sent.note })];
      return [{ secret: listed[0] }, 201];
    },
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Add a secret' }));
  const dialog = await screen.findByRole('dialog');
  // names are made capitals, as integrations write them
  fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'bench-token' } });
  expect(within(dialog).getByLabelText('Name')).toHaveValue('BENCH_TOKEN');
  fireEvent.change(within(dialog).getByLabelText('Value'), { target: { value: 's3cr3t' } });
  const add = within(dialog).getByRole('button', { name: 'Add the secret' });
  expect(add).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText('Hosts it may be sent to'), { target: { value: 'Bench.example.com, bench.example.com' } });
  fireEvent.click(add);
  await waitFor(() => expect(calls(fetch, 'PUT', api)).toHaveLength(1));
  const [url, init] = calls(fetch, 'PUT', api)[0];
  expect(new URL(url, 'http://localhost').searchParams.get('project')).toBe(project);
  expect(JSON.parse(init.body)).toEqual({ name: 'BENCH_TOKEN', value: 's3cr3t', hosts: ['bench.example.com'], note: '' });
  expect(await screen.findByRole('table', { name: 'Secrets' })).toBeInTheDocument();
  expect(screen.queryByText('s3cr3t')).not.toBeInTheDocument();
});

test("owners change a secret's hosts without sending its value again", async () => {
  const fetch = renderPage({
    [`GET ${api}`]: { project, can_manage: true, secrets: [secret()] },
    [`PUT ${api}`]: [{ secret: secret() }, 200],
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Change' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Hosts it may be sent to'), { target: { value: 'bench.example.com bench2.example.com' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(calls(fetch, 'PUT', api)).toHaveLength(1));
  expect(JSON.parse(calls(fetch, 'PUT', api)[0][1].body)).toEqual({ name: 'BENCH_TOKEN', hosts: ['bench.example.com', 'bench2.example.com'], note: 'The bench API' });
});

test("owners remove a secret after confirming", async () => {
  const fetch = renderPage({
    [`GET ${api}`]: { project, can_manage: true, secrets: [secret()] },
    [`DELETE ${api}/BENCH_TOKEN`]: [{ deleted: true }, 200],
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Remove BENCH_TOKEN' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
  await waitFor(() => expect(calls(fetch, 'DELETE', `${api}/BENCH_TOKEN`)).toHaveLength(1));
});

test("scopes and hosts", () => {
  expect(scopes_of('group/repo/sub')).toEqual(['group/repo/sub', 'group/repo', 'group']);
  expect(parse_hosts(' A.example.com,b.example.com.\nA.example.com ')).toEqual(['a.example.com', 'b.example.com']);
});
