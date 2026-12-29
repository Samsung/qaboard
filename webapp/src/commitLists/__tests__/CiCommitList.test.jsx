/**
 * The project's page lists commits one page at a time, and searches all of them on the server.
 * Run with: cd webapp && npm test -- CiCommitList
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, unstable_HistoryRouter as HistoryRouter } from 'react-router';

import CiCommitList from '../CiCommitList';
import { ComparisonProvider } from '../../comparison/useComparison';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';


const project = 'group/proj';
const nb_commits = 120;
const commits = Array.from({ length: nb_commits }, (_, i) => {
  const date = new Date(Date.UTC(2026, 9, 1, 12) - i * 3600 * 1000).toISOString();
  return {
    id: `${String(i).padStart(4, '0')}abcdef`,
    message: `Commit number ${i}.`,
    branch: 'master',
    committer_name: 'alice',
    authored_datetime: date,
    authored_date: date.slice(0, 10),
    batches: { default: { label: 'default', valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0, aggregated_metrics: {} } },
  };
});

const json = (data, headers = {}, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', ...headers } });

// A server with pagination
const fetchMock = vi.fn(async url => {
  const { pathname, searchParams } = new URL(url, 'http://localhost');
  if (pathname.startsWith('/api/v1/commits')) {
    const q = searchParams.get('q');
    const matching = q ? commits.filter(c => c.message.includes(q)) : commits;
    const limit = Number(searchParams.get('limit'));
    const offset = Number(searchParams.get('offset'));
    return json(matching.slice(offset, offset + limit), { 'X-Has-More': String(offset + limit < matching.length) });
  }
  if (pathname === '/api/v1/project')
    return json({ git: { path_with_namespace: project }, qatools_config: { project: { name: project } } });
  if (pathname === '/api/v1/projects')
    return json({});
  return json({ is_authenticated: false });
});

const commit_requests = () => fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.startsWith('/api/v1/commits'));
const shown_messages = () => [...document.querySelectorAll("ul > li")].map(li => li.textContent.match(/Commit number \d+\./)?.[0]).filter(Boolean);

const renderPage = (url, siteConfig = {}) => {
  const { match } = matchRoutes([{ path: '/:project_id+/commits/:name+' }, { path: '/:project_id+' }], url.split('?')[0]);
  return renderWithProviders(
    <MemoryRouter initialEntries={[url]}><RouteMatch match={match}><ComparisonProvider><CiCommitList/></ComparisonProvider></RouteMatch></MemoryRouter>,
    { siteConfig },
  );
};


describe('CiCommitList', () => {
  beforeEach(() => {
    fetchMock.mockClear();
    vi.stubGlobal('fetch', fetchMock);
    // the list of commits, not of batches (signed-in users' default)
    usePrefsStore.setState({ commitListDensity: 'comfortable', listView: 'commits' });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('loads commits one page at a time, in the date range', async () => {
    renderPage(`/${project}`);
    await screen.findByText("Commit number 0.");
    expect(shown_messages()).toHaveLength(50);
    const [first] = commit_requests();
    expect(first.searchParams.get('limit')).toBe('50');
    expect(first.searchParams.get('offset')).toBe('0');
    expect(first.searchParams.get('from')).toBeTruthy();
    expect(first.searchParams.get('q')).toBeNull();

    fireEvent.click(screen.getByText('More commits'));
    await screen.findByText("Commit number 99.");
    expect(commit_requests().at(-1).searchParams.get('offset')).toBe('50');
    expect(shown_messages()).toHaveLength(100);

    fireEvent.click(screen.getByText('More commits'));
    await screen.findByText(`Commit number ${nb_commits - 1}.`);
    // that's all, and the server has none older
    expect(screen.queryByText('More commits')).not.toBeInTheDocument();
    expect(await screen.findByText('No older commits')).toBeInTheDocument();
    expect(screen.queryByText('Older commits')).not.toBeInTheDocument();
  // renders 120 commits: slow when the whole suite runs in parallel
  }, 20_000);

  it('loads more when users scroll to the end', async () => {
    let observer_callback;
    vi.stubGlobal('IntersectionObserver', class {
      constructor(callback) { observer_callback = callback; }
      observe() {}
      disconnect() {}
    });
    renderPage(`/${project}`);
    await screen.findByText("Commit number 0.");
    act(() => observer_callback([{ isIntersecting: true }]));
    expect(await screen.findByText("Commit number 99.")).toBeInTheDocument();
  }, 20_000);

  it('searches all the commits on the server', async () => {
    renderPage(`/${project}?search=number 11`);
    await screen.findByText("Commit number 110.");
    const [request] = commit_requests();
    expect(request.searchParams.get('q')).toBe('number 11');
    // the whole history, not the date range
    expect(request.searchParams.get('from')).toBeNull();
    expect(request.searchParams.get('to')).toBeNull();
    await waitFor(() => expect(screen.getByText('11 matches')).toBeInTheDocument());
    expect(screen.getByText(/Searching all commits for/)).toBeInTheDocument();
    expect(shown_messages()).toEqual(commits.filter(c => c.message.includes('number 11')).map(c => c.message));
  });

  it('shows errors without the HTML pages servers answer with', async () => {
    const respond = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async url => url.startsWith('/api/v1/commits')
      ? new Response('<html><body><h1>Internal Server Error</h1></body></html>', { status: 500, statusText: 'Internal Server Error' })
      : respond(url));
    try {
      renderPage(`/${project}`);
      expect(await screen.findByText('Could not load the commits')).toBeInTheDocument();
      expect(screen.getByText('500 Internal Server Error')).toBeInTheDocument();
      expect(screen.getByText('Retry')).toBeInTheDocument();
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it('goes back to the next older commit, however old it is', async () => {
    const respond = fetchMock.getMockImplementation();
    const at = iso => ({ ...commits[0], id: `${iso}abcdef`, message: `Commit of ${iso}.`, authored_datetime: `${iso}T12:00:00.000Z`, authored_date: iso });
    const older = [at('2026-10-01'), at('2026-08-03')];
    // like the server: the dates, but ending at the latest commit when there's none in them
    fetchMock.mockImplementation(async url => {
      const { pathname, searchParams } = new URL(url, 'http://localhost');
      if (!pathname.startsWith('/api/v1/commits')) return respond(url);
      const [from, to] = ['from', 'to'].map(key => new Date(searchParams.get(key)).getTime());
      const start = Math.min(from, new Date(older[0].authored_datetime).getTime() - (to - from));
      const listed = older.filter(c => new Date(c.authored_datetime).getTime() >= start);
      const offset = Number(searchParams.get('offset') ?? 0);
      const limit = Number(searchParams.get('limit'));
      return json(listed.slice(offset, offset + limit), { 'X-Has-More': String(offset + limit < listed.length) });
    });
    try {
      // on the app's history: the button changes the URL
      act(() => history.replace(`/${project}?from=2026-11-01&to=2026-11-03`));
      const { match } = matchRoutes([{ path: '/:project_id+' }], `/${project}`);
      renderWithProviders(<HistoryRouter history={history}><RouteMatch match={match}><ComparisonProvider><CiCommitList/></ComparisonProvider></RouteMatch></HistoryRouter>);
      await screen.findByText('Commit of 2026-10-01.');
      expect(screen.queryByText('Commit of 2026-08-03.')).not.toBeInTheDocument();
      // 7 more days wouldn't reach it
      await waitFor(() => expect(screen.getByRole('button', { name: 'Older commits' })).not.toHaveClass('bp6-loading'));
      fireEvent.click(screen.getByText('Older commits'));
      expect(await screen.findByText('Commit of 2026-08-03.')).toBeInTheDocument();
      expect(new URLSearchParams(window.location.search).get('from')).toBe('2026-08-03');
      expect(commit_requests().some(url => url.searchParams.get('from') === new Date(2026, 7, 3).toISOString())).toBe(true);
      expect(await screen.findByText('No older commits')).toBeInTheDocument();
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it('says how results get there, and offers to look further in the past', async () => {
    const respond = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async url => url.startsWith('/api/v1/commits') ? json([]) : respond(url));
    try {
      renderPage(`/${project}`);
      expect(await screen.findByText('No commits with results in the last 3 days')).toBeInTheDocument();
      expect(screen.getByText('Set up your CI')).toHaveAttribute('href', expect.stringMatching(/docs\/ci-integration$/));
      expect(screen.getByText('Search 7 more days')).toBeInTheDocument();
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it('hides Retry when retrying would not help', async () => {
    const respond = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async url => url.startsWith('/api/v1/commits')
      ? json({ error: "You don't have access to this project." }, {}, 403)
      : respond(url));
    try {
      renderPage(`/${project}`);
      expect(await screen.findByText("You don't have access to the commits")).toBeInTheDocument();
      expect(screen.queryByText('Retry')).not.toBeInTheDocument();
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it("says when a branch has no results at all, with the branches of a similar name", async () => {
    const respond = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async url => url.startsWith('/api/v1/commits') ? json([])
      : url.startsWith('/api/v1/project/branches') ? json(['origin/feature-x-2', 'feature-x-old'])
      : respond(url));
    try {
      renderPage(`/${project}/commits/feature-x`);
      expect(await screen.findByText("See the project's commits")).toHaveAttribute('href', `/${project}/commits`);
      expect(screen.getByText(/QA-Board has no commits of this branch/)).toBeInTheDocument();
      expect(screen.getByText('feature-x-2')).toHaveAttribute('href', `/${project}/commits/feature-x-2`);
      expect(screen.queryByText(/No commits with results/)).not.toBeInTheDocument();
      const request = fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).find(url => url.pathname === '/api/v1/project/branches');
      expect(request.searchParams.get('q')).toBe('feature-x');
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it("keeps the date range's empty state on branches that have results", async () => {
    const respond = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async url => url.startsWith('/api/v1/commits') ? json([])
      : url.startsWith('/api/v1/project/branches') ? json(['feature-x', 'feature-x-2'])
      : respond(url));
    try {
      renderPage(`/${project}/commits/feature-x`);
      expect(await screen.findByText('No commits with results in the last 3 days')).toBeInTheDocument();
      expect(screen.queryByText(/QA-Board has no commits of this branch/)).not.toBeInTheDocument();
    } finally {
      fetchMock.mockImplementation(respond);
    }
  });

  it('says when nothing matches', async () => {
    renderPage(`/${project}?search=nothing-like-this`);
    expect(await screen.findByText('No commit matches your search')).toBeInTheDocument();
  });

  it('shows commits on one line each in compact mode, and remembers it', async () => {
    renderPage(`/${project}?search=number 11`);
    await screen.findByText("Commit number 110.");
    const density = screen.getByRole('radiogroup', { name: 'Commit list density' });
    expect(within(density).getByRole('radio', { name: 'Comfortable' })).toHaveAttribute('aria-checked', 'true');
    // comfortable: the date and committer in a sentence
    expect(screen.getAllByText('by alice').length).toBeGreaterThan(0);

    fireEvent.click(within(density).getByRole('radio', { name: 'Compact' }));
    expect(JSON.parse(localStorage.getItem('qaboard-prefs')).state.commitListDensity).toBe('compact');
    expect(within(density).getByRole('radio', { name: 'Compact' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByText('by alice')).not.toBeInTheDocument();
    // the same commits, the whole message on hover
    expect(shown_messages()).toEqual(commits.filter(c => c.message.includes('number 11')).map(c => c.message));
    expect(screen.getByText('Commit number 110.')).toHaveAttribute('title', 'Commit number 110.');
    expect(screen.getAllByRole('link', { name: 'alice' })[0]).toHaveAttribute('href', `/${project}/committer/alice`);
  });

  it("shows the project's things to try on its page, folded on demand", async () => {
    usePrefsStore.setState({ showcasesFolded: {} });
    const showcases = [
      { project, title: 'Compare two tunings', text: 'Side by side.', link: `/${project}/commit/0000abcdef?selected_views=output-list` },
      { project: 'other/proj', title: 'Elsewhere', text: null, link: '/other/proj' },
    ];
    renderPage(`/${project}`, { showcases });
    await screen.findByText("Commit number 0.");
    const section = within(screen.getByRole('region', { name: 'Things to try' }));
    expect(section.getByRole('link', { name: /Compare two tunings/ })).toHaveAttribute('href', `/${project}/commit/0000abcdef?selected_views=output-list`);
    expect(screen.queryByText('Elsewhere')).not.toBeInTheDocument();
    fireEvent.click(section.getByRole('button', { name: 'Hide the things to try' }));
    expect(section.queryByRole('link', { name: /Compare two tunings/ })).not.toBeInTheDocument();
    expect(usePrefsStore.getState().showcasesFolded).toEqual({ [project]: true });
    fireEvent.click(section.getByRole('button', { name: 'Show the things to try' }));
    expect(section.getByRole('link', { name: /Compare two tunings/ })).toBeInTheDocument();
  });

  it('shows no things to try on branches', async () => {
    renderPage(`/${project}/commits/master`, { showcases: [{ project, title: 'Compare two tunings', text: null, link: `/${project}` }] });
    await screen.findByText("Commit number 0.");
    expect(screen.queryByRole('region', { name: 'Things to try' })).not.toBeInTheDocument();
  });

  it('ignores densities it does not know', async () => {
    usePrefsStore.setState({ commitListDensity: 'cozy' });
    renderPage(`/${project}?search=number 11`);
    await screen.findByText("Commit number 110.");
    expect(screen.getByRole('radio', { name: 'Comfortable' })).toHaveAttribute('aria-checked', 'true');
  });
});
