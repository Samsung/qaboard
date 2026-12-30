/**
 * The project's page shows signed-in users their batches first, everyone's one click away, and hides the CI's by
 * default. Whose, hiding the CI and batches or commits are independent choices.
 * Run with: cd webapp && npm test -- ProjectScope
 */
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import CiCommitList from '../CiCommitList';
import { ComparisonProvider } from '../../comparison/useComparison';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { makeQueryClient, renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';
import { logged_out_user } from '../../api/queries';
import { useOwnResults } from '../commitsList';


const project = 'group/proj';
const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', is_admin: false };
const date = new Date().toISOString();
const batch = (label, extra = {}) => ({ id: label.length, label, origin: 'ci', user_name: 'qaboard', latest_output_datetime: date, created_date: date, data: {}, valid_outputs: 2, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0, aggregated_metrics: {}, ...extra });
const commit = (id, message, batches, extra = {}) => ({
  id, message, branch: 'feature', committer_name: 'Alice', authored_datetime: date, authored_date: date.slice(0, 10),
  batches: Object.fromEntries(batches.map(b => [b.label, b])), ...extra,
});
const everyone = [
  commit('a'.repeat(40), 'Bob on master', [batch('default')], { committer_name: 'Bob', branch: 'master' }),
  commit('b'.repeat(40), 'Alice tunes', [batch('default'), batch('sweep', { origin: 'webapp', user_name: 'alice' })]),
];
const mine = [everyone[1]];
const ci_only = commit('e'.repeat(40), 'Alice fixes', [batch('default')]);
const my_batches = [
  { ...batch('sweep', { origin: 'webapp', user_name: 'alice', pending_outputs: 3, running_outputs: 1 }), project, commit: { id: 'b'.repeat(40), branch: 'feature', message: 'Alice tunes', committer_name: 'Alice' } },
  { ...batch('@alice| try', { id: 99, origin: 'local', user_name: 'alice' }), project, commit: { id: 'c'.repeat(40), branch: 'feature', message: 'Alice tries', committer_name: 'Alice' } },
];
const deleted_batch = { ...batch('@alice| old', { id: 'deleted-1', origin: 'local', user_name: 'alice', valid_outputs: 0, deleted: { at: date, by: 'bob', runs: 4 } }), project, commit: { id: 'd'.repeat(40), branch: 'feature', message: 'Alice deleted', committer_name: 'Alice' } };

const json = (data, headers = {}) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json', ...headers } });
let has_mine = true;
let has_my_commits = true;
// her commits only have batches from the CI
let only_ci = false;
let with_deleted = [];
// lists of commits are answered after it
let held = null;
const fetchMock = vi.fn(async url => {
  const { pathname, searchParams } = new URL(url, 'http://localhost');
  if (pathname === '/api/v1/commit-counts') return json({ all: 2, mine: has_mine ? 1 : 0, without_ci: 1, mine_without_ci: has_mine ? 1 : 0 });
  if (pathname === '/api/v1/batches') {
    if (searchParams.get('scope') !== 'mine') return json(my_batches, { 'X-Has-More': 'false' });
    const deleted = searchParams.get('with_deleted') === 'true' ? with_deleted : [];
    return json(has_mine && !only_ci ? [...my_batches, ...deleted] : [], { 'X-Has-More': 'false' });
  }
  if (pathname.startsWith('/api/v1/commits')) {
    await held;
    if (pathname === '/api/v1/commits/master') return json([everyone[0]]);
    const list = searchParams.get('scope') === 'mine' ? (has_mine && has_my_commits ? (only_ci ? [ci_only] : mine) : []) : everyone;
    return json(searchParams.get('origin') ? list.filter(c => Object.values(c.batches).some(b => b.origin !== 'ci')) : list, { 'X-Has-More': 'false' });
  }
  if (pathname === '/api/v1/project')
    return json({ git: { path_with_namespace: project, default_branch: 'master' }, qatools_config: { project: { name: project } } });
  if (pathname === '/api/v1/projects') return json({});
  return json({});
});
const requests = path => fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname === path);

const renderPage = (url, user = alice, queryClient = undefined) => {
  const { match } = matchRoutes([{ path: '/:project_id+/commits/:name+' }, { path: '/:project_id+' }], url.split('?')[0]);
  return renderWithProviders(
    <MemoryRouter initialEntries={[url]}><RouteMatch match={match}><ComparisonProvider><CiCommitList/></ComparisonProvider></RouteMatch></MemoryRouter>,
    { siteConfig: {}, user, queryClient },
  );
};

describe('the project page for signed-in users', () => {
  beforeEach(() => {
    has_mine = true;
    has_my_commits = true;
    held = null;
    only_ci = false;
    with_deleted = [];
    fetchMock.mockClear();
    vi.stubGlobal('fetch', fetchMock);
    vi.spyOn(history, 'push').mockImplementation(() => {});
    usePrefsStore.setState({ commitListDensity: 'comfortable', listScope: {}, listHideCi: {}, listView: null });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('lists their batches first, with their progress, and where master is', async () => {
    renderPage(`/${project}`);
    const list = await screen.findByRole('list', { name: 'Batches' });
    expect(within(list).getByText('sweep')).toBeInTheDocument();
    expect(within(list).getByText('web app')).toBeInTheDocument();
    expect(within(list).getByText('2/5')).toBeInTheDocument();
    expect(requests('/api/v1/batches').some(url => url.searchParams.get('scope') === 'mine')).toBe(true);
    expect(requests('/api/v1/commits/')[0]?.searchParams.get('scope') ?? 'mine').toBe('mine');
    // whoever committed it
    expect(await screen.findByText('Latest on master')).toBeInTheDocument();
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    // everyone's one click away: the toggle, not a second one
    expect(screen.queryByText(/by everyone/)).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Yours/ })).toBeChecked();
    // the CI's are hidden by default: people ran things here
    expect(screen.getByLabelText('Hide the CI')).toBeChecked();
    expect(requests('/api/v1/batches').filter(url => url.searchParams.get('scope') === 'mine' && url.searchParams.get('limit') !== '1').every(url => url.searchParams.get('origin') === 'webapp,local')).toBe(true);
    // commits are counted in their list, not with batches, which aren't about the dates
    expect(screen.queryByText(/Your 1 commit/)).not.toBeInTheDocument();
    // the commit's message leads the row, and opens the batch
    expect(within(list).getByRole('link', { name: 'Alice tunes' })).toHaveAttribute('href', `/${project}/commit/${'b'.repeat(40)}?batch=sweep&batch_ref=sweep`);
  });

  it('compares two batches', async () => {
    renderPage(`/${project}`);
    const list = await screen.findByRole('list', { name: 'Batches' });
    fireEvent.click(within(list).getByLabelText('Select sweep to compare it'));
    expect(screen.getByText(/Pick another batch to compare/)).toBeInTheDocument();
    fireEvent.click(within(list).getByLabelText('Select try to compare it'));
    fireEvent.click(screen.getByRole('button', { name: /Compare/ }));
    expect(history.push).toHaveBeenCalledWith(`/${project}/commit/${'b'.repeat(40)}?batch=sweep&reference=${'c'.repeat(40)}&batch_ref=%40alice%7C+try`);
  });

  it('keeps theirs when they only have batches, from old commits', async () => {
    has_my_commits = false;
    renderPage(`/${project}`);
    expect(await screen.findByRole('list', { name: 'Batches' })).toBeInTheDocument();
    expect(screen.queryByText(/You have no commits or batches/)).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Yours/ })).toBeChecked();
  });

  it("shows everyone's when they have nothing in the project", async () => {
    has_mine = false;
    renderPage(`/${project}?view=commits`);
    expect(await screen.findByText(/You have no commits or batches in this project yet/)).toBeInTheDocument();
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Everyone/ })).toBeChecked();
  });

  // found in an earlier session: `keys` is what localStorage has
  const remember = results => useOwnResults.setState({ keys: { [`1|${project}`]: results }, checked: {} });

  it("shows everyone's at once when they had nothing the last time, and checks", async () => {
    has_mine = false;
    remember('none');
    renderPage('/group/proj?view=commits');
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    await waitFor(() => expect(useOwnResults.getState().checked).toEqual({ [`1|${project}`]: true }));
    expect(screen.getByText(/You have no commits or batches in this project yet/)).toBeInTheDocument();
    expect(requests('/api/v1/commits/').filter(url => url.searchParams.get('scope') === 'mine')).toHaveLength(1);
  });

  it("shows theirs again when they ran something since the last time", async () => {
    remember('none');
    renderPage('/group/proj?view=commits');
    await waitFor(() => expect(useOwnResults.getState().keys).toEqual({}));
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/You have no commits or batches/)).toBe(null));
    expect(screen.getByRole('radio', { name: /Yours/ })).toBeChecked();
  });

  it("shows yesterday's list while today's loads", async () => {
    const { queryClient } = renderPage('/group/proj?view=commits');
    await screen.findByText('Alice tunes');
    const [{ queryKey, state }] = queryClient.getQueryCache().findAll({ predicate: query => query.state.data && query.queryKey[2]?.pages && query.queryKey[2].scope === 'mine' });
    cleanup();
    // the next day: the same list, with other dates
    const day_before = date => new Date(Date.parse(date) - 24 * 3600 * 1000).toISOString();
    const { from, to } = queryKey[2];
    const next = makeQueryClient();
    for (const query of queryClient.getQueryCache().getAll().filter(query => query.queryKey[0] !== 'commits'))
      next.setQueryData(query.queryKey, query.state.data);
    next.setQueryData([queryKey[0], project, { ...queryKey[2], from: day_before(from), to: day_before(to) }], state.data);
    let answer;
    held = new Promise(resolve => { answer = resolve; });
    renderPage('/group/proj?view=commits', alice, next);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    expect(screen.queryByText(/Loading the commits/)).toBe(null);
    expect(screen.getByLabelText('Refreshing the list')).toBeInTheDocument();
    await act(async () => answer());
    await waitFor(() => expect(screen.queryByLabelText('Refreshing the list')).toBe(null));
    expect(screen.getByText('Alice tunes')).toBeInTheDocument();
  });

  it("shows theirs with the CI's when only the CI ran their commits", async () => {
    only_ci = true;
    const seen = [];
    const observer = new MutationObserver(() => seen.push(document.body.textContent));
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    renderPage(`/${project}`);
    expect(await screen.findByText('Alice fixes')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Your 1 commit')).toBeInTheDocument());
    observer.disconnect();
    expect(screen.getByRole('radio', { name: /Yours/ })).toBeChecked();
    expect(screen.getByLabelText('Hide the CI')).not.toBeChecked();
    // nothing false, nor another list, before it
    expect(seen.filter(text => /You have no commits|None of your commits|Alice tunes/.test(text))).toEqual([]);
    // it isn't their choice: it isn't remembered, nor in the address
    expect(usePrefsStore.getState().listHideCi).toEqual({});
    expect(history.push).not.toHaveBeenCalled();
  });

  it("asks nothing more when they have results outside the CI", async () => {
    renderPage(`/${project}?view=commits`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Your 1 commit/)).toBeInTheDocument());
    expect(requests('/api/v1/commits/').filter(url => url.searchParams.get('scope') === 'mine').every(url => url.searchParams.get('origin') === 'webapp,local')).toBe(true);
  });

  it("keeps the CI hidden when they chose to, and says why the list is empty", async () => {
    only_ci = true;
    usePrefsStore.setState({ listHideCi: { [project]: true } });
    renderPage(`/${project}?view=commits`);
    expect(await screen.findByText(/^None of your commits with results.* outside the CI$/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: "Show the CI's" })).toBeInTheDocument();
    await act(() => new Promise(resolve => setTimeout(resolve, 100)));
    expect(screen.queryByText(/You have no commits/)).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Yours/ })).toBeChecked();
  });

  it("in the list of batches, says they ran nothing and leads to their commits", async () => {
    only_ci = true;
    usePrefsStore.setState({ listView: 'batches' });
    renderPage(`/${project}`);
    expect(await screen.findByText("You haven't run anything here yet")).toBeInTheDocument();
    expect(screen.queryByText(/You have no commits/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show your commits' }));
    expect(history.push).toHaveBeenCalled();
  });

  it("shows everyone's commits when the link says so, and remembers what users pick", async () => {
    renderPage(`/${project}?scope=all&view=commits&hide_ci=0`);
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Batches' })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('2 commits')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('radio', { name: /Yours/ }));
    expect(usePrefsStore.getState().listScope[project]).toBe('mine');
    expect(history.push).toHaveBeenCalled();
  });

  it("picking whose never changes the view", async () => {
    renderPage(`/${project}?scope=all`);
    expect(await screen.findByRole('list', { name: 'Batches' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: /Yours/ }));
    const [[pushed]] = history.push.mock.calls;
    const search = new URLSearchParams(typeof pushed === 'string' ? pushed.split('?')[1] : pushed.search);
    expect(search.get('scope')).toBe('mine');
    // the URL doesn't say: the view is the remembered one, or the default, whatever the scope
    expect(search.get('view')).toBe(null);
  });

  it("lists commits when users ran nothing in the project, whatever they pick", async () => {
    has_mine = false;
    renderPage(`/${project}?scope=all`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Batches' })).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Commits/ })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: /Yours/ }));
    const [[pushed]] = history.push.mock.calls;
    expect(new URLSearchParams(typeof pushed === 'string' ? pushed.split('?')[1] : pushed.search).get('view')).toBe(null);
  });

  it('remembers the view users pick', async () => {
    renderPage(`/${project}`);
    await screen.findByRole('list', { name: 'Batches' });
    fireEvent.click(screen.getByRole('radio', { name: /Commits/ }));
    expect(usePrefsStore.getState().listView).toBe('commits');
  });

  it('lists commits when users picked them last', async () => {
    usePrefsStore.setState({ listView: 'commits' });
    renderPage(`/${project}?scope=all`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Batches' })).not.toBeInTheDocument();
  });

  it('hides the CI', async () => {
    renderPage(`/${project}?scope=all&hide_ci=1&view=commits`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    expect(requests('/api/v1/commits/').every(url => url.searchParams.get('origin') === 'webapp,local')).toBe(true);
    expect(screen.getByLabelText('Hide the CI')).toBeChecked();
    expect(await screen.findByText(/2 commits|1 commit with batches outside the CI/)).toHaveTextContent('1 commit with batches outside the CI');
  });

  it("shows the CI's by default to those who ran nothing else, also when others did", async () => {
    has_mine = false;
    renderPage(`/${project}?scope=all&view=commits`);
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    expect(screen.getByLabelText('Hide the CI')).not.toBeChecked();
    expect(requests('/api/v1/commits/').every(url => url.searchParams.get('origin') === null)).toBe(true);
  });

  it('lists the batches of the dates people picked, else all of them', async () => {
    const { unmount } = renderPage(`/${project}?scope=all&view=batches`);
    expect(await screen.findByRole('list', { name: 'Batches' })).toBeInTheDocument();
    const lists = () => requests('/api/v1/batches').filter(url => url.searchParams.get('limit') !== '1');
    expect(lists().every(url => url.searchParams.get('from') === null)).toBe(true);
    unmount();
    renderPage(`/${project}?scope=all&view=batches&from=2026-09-01&to=2026-09-03`);
    await waitFor(() => expect(lists().at(-1).searchParams.get('from')).toBe(new Date(2026, 8, 1).toISOString()));
    expect(lists().at(-1).searchParams.get('to')).toBe(new Date(2026, 8, 3, 23, 59, 59, 999).toISOString());
  });

  it("remembers showing the CI's, and the link can say so", async () => {
    renderPage(`/${project}?scope=all&view=commits`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Hide the CI'));
    expect(usePrefsStore.getState().listHideCi[project]).toBe(false);
  });

  it('searches all the commits, whatever the scope and the CI', async () => {
    renderPage(`/${project}?search=${'b'.repeat(8)}`);
    expect(await screen.findByText('Alice tunes')).toBeInTheDocument();
    const searches = requests('/api/v1/commits/').filter(url => url.searchParams.get('q'));
    expect(searches.length).toBeGreaterThan(0);
    expect(searches.every(url => url.searchParams.get('scope') === null && url.searchParams.get('origin') === null)).toBe(true);
    // the choices don't apply: they're hidden
    expect(screen.queryByRole('radio', { name: /Yours/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Hide the CI')).not.toBeInTheDocument();
  });

  it('lists batches compact too', async () => {
    usePrefsStore.setState({ commitListDensity: 'compact' });
    renderPage(`/${project}`);
    const list = await screen.findByRole('list', { name: 'Batches' });
    expect(within(list).getByRole('link', { name: 'Alice tunes' })).toBeInTheDocument();
    expect(screen.getByRole('radiogroup', { name: 'Commit list density' })).toBeInTheDocument();
  });

  it('says which batches were deleted', async () => {
    with_deleted = [deleted_batch];
    renderPage(`/${project}`);
    const list = await screen.findByRole('list', { name: 'Batches' });
    expect(within(list).getByText('Deleted')).toBeInTheDocument();
    expect(within(list).getByRole('link', { name: 'Run tests' })).toHaveAttribute('href', `/${project}/commit/${'d'.repeat(40)}?selected_views=tuning`);
    expect(within(list).getByLabelText('old was deleted')).toBeDisabled();
  });

  it('is about everyone for signed-out users', async () => {
    renderPage(`/${project}`, logged_out_user);
    expect(await screen.findByText('Bob on master')).toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: /Yours/ })).not.toBeInTheDocument();
    expect(requests('/api/v1/commits/').every(url => url.searchParams.get('scope') === null)).toBe(true);
  });
});
