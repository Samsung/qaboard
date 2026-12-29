/**
 * Integrations started from the web app, e.g. GitHub Actions workflows.
 * Run with: cd webapp && npm test -- useIntegrationStatuses
 */
import { act, renderHook, waitFor } from '@testing-library/react';

import { isWebUrl, useIntegrationStatuses } from '../useIntegrationStatuses';
import { queryClient } from '../../api/queryClient';


const json = data => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } });
const requests = fetchMock => fetchMock.mock.calls.map(([url, options]) => ({ url, body: JSON.parse(options.body) }));

const integration = { text: 'Benchmarks', githubActions: { workflow: 'bench.yml', inputs: { size: 'big' } } };
const context = {
  project: 'org/repo/sub',
  project_data: { data: { git: { hosting_type: 'github', host: 'https://github.com', web_url: 'https://github.com/org/repo', path_with_namespace: 'org/repo' } } },
  commit: { id: 'abc123', branch: 'origin/feature/x' },
  integrations: [integration],
};


describe('GitHub Actions', () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  test("starts the project's workflow, then follows the run it started", async () => {
    const fetchMock = vi.fn()
      // the server didn't see the run yet
      .mockResolvedValueOnce(json({ status: 'pending', dispatched_at: '2026-10-06T12:00:00Z' }))
      .mockResolvedValue(json({ status: 'running', id: 42 }));
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useIntegrationStatuses(context));

    act(() => result.current.triggerIntegration(integration)());
    await waitFor(() => expect(result.current.integrationStatuses.Benchmarks?.loading).toBe(false));
    const [dispatch] = requests(fetchMock);
    expect(dispatch.url).toMatch(/\/api\/v1\/github\/workflow\/dispatch\/$/);
    // the server checks users can access the project, and that the workflow is in its qaboard.yaml
    expect(dispatch.body).toMatchObject({ project: 'org/repo/sub', host: 'https://github.com', repo: 'org/repo', ref: 'feature/x', workflow: 'bench.yml', inputs: { size: 'big' } });

    act(() => result.current.startUpdateIntegrationStatuses());
    await waitFor(() => expect(result.current.integrationStatuses.Benchmarks?.data?.id).toBe(42));
    result.current.stopUpdateIntegrationStatuses();
    const [, status] = requests(fetchMock);
    expect(status.url).toMatch(/\/api\/v1\/github\/workflow\/$/);
    expect(status.body).toMatchObject({ project: 'org/repo/sub', repo: 'org/repo', commit_id: 'abc123', workflow: 'bench.yml', dispatched_at: '2026-10-06T12:00:00Z' });
  });
});


describe('Jenkins builds', () => {
  const job = { text: 'Windows', jenkins: { build_url: 'http://jenkins/job/x', params: { commit: 'abc123' } } };
  const queued = { status: 'pending', url: 'http://jenkins/queue/item/7/api/json' };
  beforeEach(() => {
    window.localStorage.clear();
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  // the server answers before Jenkins started the build, and people close the menu, which updates the statuses
  test('are followed from the queue to their page, the menu closed', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(queued))
      .mockResolvedValueOnce(json({ ...queued, status: 'BLOCKED', why: 'Waiting for next available executor' }))
      .mockResolvedValue(json({ status: 'running', web_url: 'http://jenkins/job/x/12/' }));
    vi.stubGlobal('fetch', fetchMock);
    // a link: only the menu checks it
    const { result, unmount } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [job, { text: 'Docs', href: 'https://docs.example.com' }] }));
    const status = () => result.current.integrationStatuses.Windows;

    act(() => result.current.triggerIntegration(job)());
    await waitFor(() => expect(status()?.data).toEqual(queued));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(status().data).toMatchObject({ status: 'BLOCKED', why: 'Waiting for next available executor' }));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(status().data).toEqual({ status: 'running', web_url: 'http://jenkins/job/x/12/' }));
    // it started: its page is known, the menu updates it
    await act(() => vi.advanceTimersByTimeAsync(20000));
    unmount();

    expect(requests(fetchMock)).toEqual([
      { url: '/api/v1/jenkins/build/trigger/', body: { ...job.jenkins, project: 'org/repo/sub', wait: false } },
      { url: '/api/v1/jenkins/build/', body: queued },
      { url: '/api/v1/jenkins/build/', body: { ...queued, status: 'BLOCKED', why: 'Waiting for next available executor' } },
    ]);
  });

  test("that can't be followed anymore say so, once", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(queued))
      .mockImplementation(async () => new Response(JSON.stringify({ error: 'ERROR: malformed Jenkins response' }), { status: 500, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    const { result, unmount } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [job] }));
    act(() => result.current.triggerIntegration(job)());
    await waitFor(() => expect(result.current.integrationStatuses.Windows?.data).toEqual(queued));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(result.current.integrationStatuses.Windows.error).toBeTruthy());
    await act(() => vi.advanceTimersByTimeAsync(20000));
    unmount();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});


describe('Webhooks, links and GitLab CI jobs', () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  // the server only calls the hosts of the integrations of the project's qaboard.yaml, and the commit's
  test('say which project and commit they are from', async () => {
    const webhook = { text: 'Bench', webhook: { url: 'https://bench.example.com/jobs', method: 'POST', json: { commit: 'abc123' } } };
    const link = { text: 'Docs', href: 'https://docs.example.com/camera' };
    const fetchMock = vi.fn().mockImplementation(async () => json({ status: 'pending' }));
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [webhook, link] }));

    act(() => result.current.triggerIntegration(webhook)());
    await waitFor(() => expect(result.current.integrationStatuses.Bench?.loading).toBe(false));
    act(() => result.current.startUpdateIntegrationStatuses());
    await waitFor(() => expect(result.current.integrationStatuses.Docs?.is_loaded).toBe(true));
    result.current.stopUpdateIntegrationStatuses();
    const [sent, checked] = requests(fetchMock);
    expect(sent.url).toBe('/api/v1/webhook/proxy/?project=org%2Frepo%2Fsub&commit=abc123');
    expect(sent.body).toEqual(webhook.webhook);
    expect(checked.url).toBe('/api/v1/webhook/proxy/?project=org%2Frepo%2Fsub&commit=abc123');
    expect(checked.body).toEqual({ method: 'HEAD', url: 'https://docs.example.com/camera' });
  });

  test('a link the server is too busy to check keeps its status', async () => {
    const link = { text: 'Docs', href: 'https://docs.example.com/camera' };
    const limited = () => new Response(JSON.stringify({ error: 'Too many requests', reason: 'rate_limited', retry_after: 30 }), { status: 429, statusText: 'TOO MANY REQUESTS', headers: { 'Content-Type': 'application/json' } });
    const fetchMock = vi.fn().mockResolvedValueOnce(json({ ok: true })).mockImplementation(async () => limited());
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [link] }));
    act(() => result.current.startUpdateIntegrationStatuses());
    await waitFor(() => expect(result.current.integrationStatuses.Docs?.is_loaded).toBe(true));
    act(() => result.current.startUpdateIntegrationStatuses());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.integrationStatuses.Docs?.loading).toBe(false));
    result.current.stopUpdateIntegrationStatuses();
    expect(result.current.integrationStatuses.Docs).toMatchObject({ error: null, data: { ok: true } });
  });

  test("links aren't checked through the server when its admins turned webhooks off", async () => {
    const link = { text: 'Docs', href: 'https://docs.example.com/camera' };
    const fetchMock = vi.fn().mockImplementation(async () => json({}));
    vi.stubGlobal('fetch', fetchMock);
    queryClient.setQueryData(['config'], { server_actions: { webhooks: false } });
    try {
      const { result } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [link] }));
      act(() => result.current.startUpdateIntegrationStatuses());
      result.current.stopUpdateIntegrationStatuses();
      expect(fetchMock).not.toHaveBeenCalled();
      expect(result.current.integrationStatuses.Docs?.loading).toBeFalsy();
    } finally {
      queryClient.removeQueries({ queryKey: ['config'] });
    }
  });

  test('links to our own pages are checked directly', async () => {
    const link = { text: 'Report', href: '/s/mnt/qaboard/report.html' };
    const fetchMock = vi.fn().mockImplementation(async () => new Response(null, { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [link] }));
    act(() => result.current.startUpdateIntegrationStatuses());
    await waitFor(() => expect(result.current.integrationStatuses.Report?.is_loaded).toBe(true));
    result.current.stopUpdateIntegrationStatuses();
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe(`${window.location.origin}/s/mnt/qaboard/report.html`);
    expect(options.method).toBe('HEAD');
  });

  // they come from other servers: e.g. a javascript: URL would run in QA-Board's page
  test.each([
    ['https://ci.example.com/jobs/1', true],
    ['/s/mnt/report.html', true],
    ['javascript:alert(1)', false],
    [' JavaScript:alert(1)', false],
    ['data:text/html,x', false],
    [undefined, false],
  ])('webhooks can open the web page %s: %s', (url, expected) => expect(isWebUrl(url)).toBe(expected));

  test("opens the page of a webhook's answer only if it's a web page", async () => {
    const webhook = { text: 'Bench', webhook: { url: 'https://bench.example.com/jobs', method: 'POST' } };
    const open = vi.fn();
    vi.stubGlobal('open', open);
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(json({ open: true, url: 'javascript:alert(document.domain)' }))
      .mockResolvedValueOnce(json({ open: true, url: 'https://bench.example.com/jobs/1' })));
    const { result } = renderHook(() => useIntegrationStatuses({ ...context, integrations: [webhook] }));
    for (let i = 0; i < 2; i++) {
      act(() => result.current.triggerIntegration(webhook)());
      await waitFor(() => expect(result.current.integrationStatuses.Bench?.loading).toBe(false));
    }
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    expect(open).toHaveBeenCalledWith('https://bench.example.com/jobs/1', '_blank');
  });

  test('GitLab CI jobs say their project', async () => {
    const job = { text: 'Deploy', gitlabCI: { job_name: 'deploy' } };
    const gitlab_context = { ...context, project: 'group/repo', project_data: { data: { git: { path_with_namespace: 'group/repo' } } }, integrations: [job] };
    const fetchMock = vi.fn().mockImplementation(async () => json({ id: 3, status: 'pending' }));
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useIntegrationStatuses(gitlab_context));
    act(() => result.current.triggerIntegration(job)());
    await waitFor(() => expect(result.current.integrationStatuses.Deploy?.loading).toBe(false));
    const [played] = requests(fetchMock);
    expect(played.url).toMatch(/\/api\/v1\/gitlab\/job\/play\/$/);
    expect(played.body).toMatchObject({ project: 'group/repo', project_id: 'group/repo', commit_id: 'abc123', job_name: 'deploy' });
  });
});
