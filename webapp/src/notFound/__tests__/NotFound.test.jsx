/**
 * URLs of projects that don't exist get a 404 page, not an empty project. /group lists the projects below it.
 * Run with: cd webapp && npm test -- NotFound
 */
import { act, fireEvent, screen, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ProjectNotFoundGate } from '../ProjectNotFoundGate';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { routes } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { projectQuery } from '../../api/queries';

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });

// projects: those that exist, and that users can see. refusal: what the server says of the others, [body, status]
const mockApi = (projects, refusal) => vi.stubGlobal('fetch', vi.fn(async input => {
  const url = new URL(input, 'http://localhost');
  if (url.pathname === '/api/v1/project') {
    const project = url.searchParams.get('project');
    return projects[project] ? json({}) : json(...(refusal ?? [{ error: `There is no project ${project}.` }, 404]));
  }
  if (url.pathname === '/api/v1/projects')
    return json(projects);
  return json({});
}));
afterEach(() => vi.unstubAllGlobals());
// the page is loaded on demand: once here, so that tests don't wait for it
beforeAll(() => import('../NotFoundPage'));

const Page = () => {
  const { match } = matchRoutes(routes, useLocation().pathname);
  return <RouteMatch match={match}><ProjectNotFoundGate><p>The project's page</p></ProjectNotFoundGate></RouteMatch>;
};
const alice = { is_logged: true, user_id: 1, user_name: 'alice' };
const renderAt = (pathname, user = alice, siteConfig = {}) => {
  act(() => history.replace(pathname));
  return renderWithProviders(<HistoryRouter history={history}><Page/></HistoryRouter>, { user, siteConfig });
};

const listed = { data: { qatools_config: { project: { name: 'x' } } }, latest_commit_datetime: '2026-10-01T00:00:00Z', total_commits: 1 };


test("says when there's no page, and links to all projects", async () => {
  mockApi({ 'group/repo': listed });
  renderAt('/admin/service-acounts');
  expect(await screen.findByRole('heading', { name: '404 Page not found' })).toBeInTheDocument();
  expect(screen.getByText('/admin/service-acounts')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'All projects' })).toHaveAttribute('href', '/projects');
  expect(screen.queryByText("The project's page")).not.toBeInTheDocument();
});

test("compares the URL to the page users expected: the wipe's divider moves", async () => {
  mockApi({});
  renderAt('/nope');
  // the expected page covers everything, then the wipe uncovers this URL's side
  const divider = await screen.findByRole('separator', { name: 'Wipe' });
  expect(divider).toHaveAttribute('aria-valuenow', '0');
  await vi.waitFor(() => expect(divider).toHaveAttribute('aria-valuenow', '50'));
  fireEvent.keyDown(divider, { key: 'ArrowLeft' });
  expect(divider).toHaveAttribute('aria-valuenow', '45');
  expect(screen.getByText('this URL')).toBeInTheDocument();
  // names are in two parts, to cut long ones in the middle
  expect(screen.getByText((_, element) => element.matches('.qa-side-text') && element.textContent === 'the page you expected')).toBeInTheDocument();
  expect(screen.getByText('-100%')).toBeInTheDocument();
});

test('links to the closest project above the URL', async () => {
  mockApi({ 'group/repo': listed });
  renderAt('/group/repo/typo/commits');
  expect(await screen.findByRole('button', { name: 'Open group/repo' })).toHaveAttribute('href', '/group/repo');
});

describe('the pages that a group would have if it were a project, /group/trends', () => {
  const two = { 'group/a': listed, 'group/b': listed };
  test.each([
    ['signed out', { is_logged: false }, [{ error: 'Sign in to see group.', reason: 'sign_in_required', may_not_exist: true }, 401]],
    ['signed in', alice, undefined],
  ])("say that it's a group, and list its projects without asking to sign in: %s", async (_, user, refusal) => {
    mockApi(two, refusal);
    renderAt('/group/trends/main', user);
    expect(await screen.findByRole('link', { name: 'a' })).toHaveAttribute('href', '/group/a');
    expect(screen.getByRole('heading', { level: 1, name: 'group' })).toBeInTheDocument();
    expect(screen.getByText('/group/trends/main')).toBeInTheDocument();
    expect(screen.queryByText("The project's page")).not.toBeInTheDocument();
  });
});

describe("a group's page, /group", () => {
  const two = { 'group/a': listed, 'group/b': { ...listed, latest_human_activity: null }, 'groupie/c': listed };
  const names = () => screen.getAllByTestId('explore-node').map(node => within(node).getByRole('heading', { level: 2 }).textContent);
  const sign_in = [{ error: 'Sign in to see group.', reason: 'sign_in_required', may_not_exist: true }, 401];
  const hidden = [{ error: "You don't have access to group, or it doesn't exist.", reason: 'missing_role', required: 'viewer', project: 'group', owners: [], can_request: true, may_not_exist: true }, 403];

  test('lists its public projects to signed-out visitors, also the quiet ones', async () => {
    mockApi(two, sign_in);
    renderAt('/group', { is_logged: false });
    expect(await screen.findByRole('heading', { level: 1, name: 'group' })).toBeInTheDocument();
    expect(names()).toEqual(['a', 'b']);
    expect(screen.getByRole('link', { name: 'b' })).toHaveAttribute('href', '/group/b');
    expect(screen.getByText(/^2 public projects/)).toHaveTextContent('2 public projects. Sign in to see those shared with you.');
    expect(screen.queryByText(/is a group of projects/)).not.toBeInTheDocument();
    expect(screen.queryByText("The project's page")).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request access' })).not.toBeInTheDocument();
    expect(document.title).toMatch(/^group · /);
  });

  test('lists them to signed-in users: when there is no such project, or when they may not know', async () => {
    mockApi(two);
    const { unmount } = renderAt('/group');
    expect(await screen.findByText('2 projects')).toBeInTheDocument();
    expect(names()).toEqual(['a', 'b']);
    expect(screen.queryByRole('button', { name: 'Request access' })).not.toBeInTheDocument();
    unmount();
    mockApi(two, hidden);
    renderAt('/group');
    expect(await screen.findByRole('button', { name: 'Request access' })).toHaveAttribute('href', '/group/access');
    expect(names()).toEqual(['a', 'b']);
  });

  test("isn't shown without projects to list, nor for a private project: they say why", async () => {
    mockApi({ 'other/a': listed }, sign_in);
    const refused = queryClient => vi.waitFor(() => {
      expect(queryClient.getQueryState(projectQuery('group').queryKey)?.error).toBeTruthy();
      expect(queryClient.getQueryState(['projects'])?.status).not.toBe('pending');
    });
    const { unmount, queryClient: signed_out } = renderAt('/group', { is_logged: false });
    await refused(signed_out);
    expect(await screen.findByText("The project's page")).toBeInTheDocument();
    unmount();
    mockApi(two, [{ error: 'You need the viewer role.', reason: 'missing_role', required: 'viewer', project: 'group', owners: [{ type: 'user', id: 2, name: 'bob' }] }, 403]);
    const { queryClient } = renderAt('/group');
    await vi.waitFor(() => expect(queryClient.getQueryState(projectQuery('group').queryKey)?.error?.response?.status).toBe(403));
    await act(async () => {});
    expect(screen.getByText("The project's page")).toBeInTheDocument();
  });

  test('can be filtered when it has many projects', async () => {
    mockApi(Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`group/p${i}`, listed])), sign_in);
    renderAt('/group', { is_logged: false });
    fireEvent.change(await screen.findByRole('textbox', { name: 'Filter projects' }), { target: { value: 'p11' } });
    expect(names()).toEqual(['p11']);
    fireEvent.change(screen.getByRole('textbox', { name: 'Filter projects' }), { target: { value: 'nope' } });
    expect(screen.getByText('No matching projects')).toBeInTheDocument();
  });

  test('sorts them by name, and finds them by their description', async () => {
    const project = (day, description) => ({ data: { qatools_config: { project: { description } } }, latest_commit_datetime: `2026-10-${day}T00:00:00Z`, total_commits: 1 });
    mockApi(Object.fromEntries(Array.from({ length: 11 }, (_, i) => [`group/p${10 + i}`, project(10 + i, i === 3 ? 'A warehouse robot' : 'Something else')])), sign_in);
    renderAt('/group', { is_logged: false });
    const sort = await screen.findByRole('combobox', { name: 'Sort' });
    expect(names()[0]).toBe('p20');
    fireEvent.change(sort, { target: { value: 'name' } });
    expect(names()[0]).toBe('p10');
    fireEvent.change(screen.getByRole('textbox', { name: 'Filter projects' }), { target: { value: 'robot' } });
    expect(names()).toEqual(['p13']);
  });

  test("shows its projects' things to try, first", async () => {
    mockApi(two, sign_in);
    renderAt('/group', { is_logged: false }, { showcases: [{ project: 'group/b', title: 'Spot the halos', link: '/group/b/commit/abc' }] });
    expect(await screen.findByRole('link', { name: 'Spot the halos' })).toHaveAttribute('href', '/group/b/commit/abc');
    expect(names()).toEqual(['b', 'a']);
  });

  test('links to Explore and the groups above', async () => {
    mockApi({ 'org/team/a': listed, 'org/team/b': listed }, sign_in);
    renderAt('/org/team', { is_logged: false });
    const above = await screen.findByRole('navigation', { name: 'Breadcrumbs' });
    expect(within(above).getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['/projects', '/org']);
  });
});

test("projects that exist show their pages, and the Access page stays for groups of projects", async () => {
  mockApi({ 'group/repo': listed });
  const { queryClient } = renderAt('/group/repo/commits');
  expect(await screen.findByText("The project's page")).toBeInTheDocument();

  act(() => history.replace('/group/access'));
  await vi.waitFor(() => expect(queryClient.getQueryState(projectQuery('group').queryKey)?.error?.response?.status).toBe(404));
  expect(screen.getByText("The project's page")).toBeInTheDocument();
});
