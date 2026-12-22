/**
 * The Access page's Agents section: a project's agents and whether they run, what they were asked lately, and the
 * CI workflow QA-Board starts when none of them runs.
 * Run with: cd webapp && npm test -- agents
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';

import { Agents } from '../Agents';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

// Answers by "METHOD /path"
const mockApi = routes => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
  const { pathname } = new URL(url, 'http://localhost');
  const answer = routes[`${init.method ?? 'GET'} ${pathname}`];
  if (!answer) return json({});
  const [data, status] = typeof answer === 'function' ? answer(url, init) : [answer, 200];
  return json(data, status);
});
const calls = (fetch, method, path) => fetch.mock.calls.filter(([url, init]) => (init?.method ?? 'GET') === method && new URL(url, 'http://localhost').pathname === path);

const project = 'acme/app';
const alice = { is_logged: true, user_id: 2, user_name: 'alice', full_name: 'Alice', is_admin: false };
const agents = {
  enabled: true, exclusive: true, dispatch: null,
  agents: [
    { id: 1, name: 'korea', account: 'acme/runner[bot]', online: true, busy: false, seen_at: new Date().toISOString(), version: '1.2.0', refs: ['main'], repositories: ['github.com/acme/*'] },
    { id: 2, name: 'india', account: 'acme/runner[bot]', online: false, seen_at: null, version: null, refs: null, repositories: null },
    { id: 3, name: 'old', account: 'acme/runner[bot]', online: false, expired: true, expires_at: '2026-01-01T00:00:00Z', seen_at: '2025-12-31T00:00:00Z' },
    { id: 4, name: 'lab', account: 'acme/lab', online: true, busy: false, seen_at: new Date().toISOString(), version: '1.2.0', batches: false, export_roots: ['results', 'scratch'] },
  ],
  requests: [{ id: 'a', status: 'failed', commit: '3f2a9c1d04', batch_label: 'night', agent: 'korea', created_at: new Date().toISOString(), message: "The commit isn't on main." }],
};

describe('Agents', () => {
  afterEach(() => vi.restoreAllMocks());

  it('lists the agents, whether they run, and what they were asked', async () => {
    mockApi({ 'GET /api/v1/agents': agents, 'GET /api/v1/agents/dispatch': { dispatch: null } });
    renderWithProviders(<Agents project={project}/>, { user: alice, siteConfig: {} });
    const korea = await screen.findByTestId('agent-korea');
    expect(within(korea).getByText('Running')).toBeInTheDocument();
    expect(korea).toHaveTextContent('Batches of github.com/acme/*');
    // the exports people send it (qa agent run --export-to), and the page says how
    expect(screen.getByTestId('agent-lab')).toHaveTextContent('No batchesExports into results, scratch');
    expect(screen.getByRole('region', { name: 'Agents' })).toHaveTextContent('With --export-to NAME=FOLDER, it also writes the exports people send to it');
    // the server's admins turn exports to team machines on (storage.export_destinations): not by default
    expect(screen.getByRole('region', { name: 'Agents' })).toHaveTextContent("the export dialog offers its folders as A team machine, once the server's administrators add agent to Export destinations (Admin → Settings → Storage).");
    expect(within(screen.getByTestId('agent-india')).getByText('Never started')).toBeInTheDocument();
    expect(screen.getByText("The commit isn't on main.")).toBeInTheDocument();
    expect(within(screen.getByTestId('agent-old')).getByText('Token expired')).toBeInTheDocument();
    expect(await screen.findByText(/No machine to keep running/)).toBeInTheDocument();
  });

  it('says how long batches wait, and owners change it', async () => {
    const settings = wait_minutes => ({ project, can_manage: true, agents: { wait_minutes, server_wait_minutes: 15 } });
    const fetch = mockApi({
      'GET /api/v1/agents': agents,
      'GET /api/v1/agents/dispatch': { dispatch: null },
      'GET /api/v1/project/settings': settings(null),
      'POST /api/v1/project/settings/agents': (url, init) => {
        const { wait_minutes } = JSON.parse(init.body);
        return wait_minutes > 525600 ? [{ error: "wait_minutes: too long" }, 400] : [settings(wait_minutes)];
      },
    });
    renderWithProviders(<Agents project={project}/>, { user: alice, siteConfig: { email_notifications: true } });
    expect(await screen.findByTestId('agents-wait')).toHaveTextContent("a batch waits 15 minutes, then it expires and who started it gets an email (the server's setting).");
    const sent = () => calls(fetch, 'POST', '/api/v1/project/settings/agents').map(([, init]) => JSON.parse(init.body).wait_minutes);
    const change = () => fireEvent.click(screen.getByRole('button', { name: 'Change how long batches wait' }));
    change();
    expect(screen.getByRole('radio', { name: 'As long as the server says: 15 minutes' })).toBeChecked();
    fireEvent.change(screen.getByLabelText('Unit'), { target: { value: 'days' } });
    // what the server refuses stays in the dialog
    fireEvent.change(screen.getByLabelText('How long'), { target: { value: '900' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('too long');
    fireEvent.change(screen.getByLabelText('How long'), { target: { value: '0' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('How long'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByTestId('agents-wait')).toHaveTextContent('a batch waits 2 days, then it expires and who started it gets an email.'));
    await waitFor(() => expect(screen.queryByRole('radio', { name: 'This long:' })).not.toBeInTheDocument());
    change();
    expect(screen.getByLabelText('How long')).toHaveValue(2);
    fireEvent.click(screen.getByRole('radio', { name: /^Until an agent comes/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByTestId('agents-wait')).toHaveTextContent('a batch waits until one comes, even days later.'));
    expect(sent()).toEqual([900 * 1440, 2880, 0]);
  });

  it('sets the CI workflow, and shows what GitHub answers', async () => {
    let saved = null;
    const fetch = mockApi({
      'GET /api/v1/agents': agents,
      'GET /api/v1/agents/dispatch': () => [{ dispatch: saved }],
      'PUT /api/v1/agents/dispatch': (url, init) => {
        const body = JSON.parse(init.body);
        if (body.workflow === 'missing.yml')
          return [{ error: "GitHub doesn't show the workflow missing.yml of acme/app: HTTP 404." }, 400];
        saved = { project, ...body, ref: 'main', token: 'project', usable: true };
        return [{ dispatch: saved }, 201];
      },
    });
    renderWithProviders(<Agents project={project}/>, { user: alice, siteConfig: {} });
    fireEvent.click(await screen.findByText('Set a workflow'));
    fireEvent.change(screen.getByLabelText(/^Repository/), { target: { value: 'acme/app' } });
    fireEvent.change(screen.getByLabelText(/^Workflow file/), { target: { value: 'missing.yml' } });
    fireEvent.change(screen.getByLabelText(/^GitHub token/), { target: { value: 'github_pat_x' } });
    fireEvent.click(screen.getByText('Check with GitHub and save'));
    expect(await screen.findByRole('alert')).toHaveTextContent("GitHub doesn't show the workflow missing.yml");
    fireEvent.change(screen.getByLabelText(/^Workflow file/), { target: { value: 'qaboard-agent.yml' } });
    fireEvent.click(screen.getByText('Check with GitHub and save'));
    await waitFor(() => expect(screen.getByText('Change')).toBeInTheDocument());
    const [, init] = calls(fetch, 'PUT', '/api/v1/agents/dispatch').at(-1);
    expect(JSON.parse(init.body)).toEqual({ repo: 'acme/app', workflow: 'qaboard-agent.yml', token: 'github_pat_x' });
    // the token is never shown again
    expect(screen.queryByDisplayValue('github_pat_x')).not.toBeInTheDocument();
    expect(screen.getByText(/the project's GitHub token/)).toBeInTheDocument();
  });

  it('sets a GitLab pipeline with a trigger token', async () => {
    const fetch = mockApi({ 'GET /api/v1/agents': agents, 'GET /api/v1/agents/dispatch': { dispatch: null }, 'PUT /api/v1/agents/dispatch': () => [{ dispatch: {} }, 201] });
    renderWithProviders(<Agents project={project}/>, { user: alice, siteConfig: {} });
    fireEvent.click(await screen.findByText('Set a workflow'));
    fireEvent.click(screen.getByLabelText('GitLab CI'));
    expect(screen.queryByLabelText(/^Workflow file/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Project/), { target: { value: 'acme/camera/app' } });
    // GitLab needs the branch
    expect(screen.getByText('Save').closest('button')).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/^Branch/), { target: { value: 'main' } });
    fireEvent.change(screen.getByLabelText(/^Pipeline trigger token/), { target: { value: 'glptt-x' } });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(calls(fetch, 'PUT', '/api/v1/agents/dispatch')).toHaveLength(1));
    expect(JSON.parse(calls(fetch, 'PUT', '/api/v1/agents/dispatch')[0][1].body)).toEqual({ provider: 'gitlab', repo: 'acme/camera/app', ref: 'main', token: 'glptt-x' });
  });

  it("says when a folder's workflow runs the project's batches", async () => {
    mockApi({
      'GET /api/v1/agents': { ...agents, dispatch: { project: 'acme', repo: 'acme/app', workflow: 'qaboard-agent.yml', ref: 'main', label: 'qaboard-agent.yml of acme/app' } },
      'GET /api/v1/agents/dispatch': { dispatch: null },
    });
    renderWithProviders(<Agents project={project}/>, { user: alice, siteConfig: {} });
    expect(await screen.findByText(/runs this project's batches too/)).toBeInTheDocument();
  });
});
