/**
 * The sidebar shows the project's navigation on commit lists and on the Trends page.
 * Run with: cd webapp && npm test -- AppSider.test
 */
import { act, fireEvent, screen, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import AppSider from '../AppSider';
import { ComparisonProvider } from '../hooks';
import { history, matchRoutes, RouteMatch } from '../router';
import { routes } from '../routes';
import { renderWithProviders } from '../test-utils';
import { usePrefsStore } from '../stores/prefs';

const Page = () => {
  const { match } = matchRoutes(routes, useLocation().pathname);
  return <RouteMatch match={match}><ComparisonProvider><AppSider/></ComparisonProvider></RouteMatch>;
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async input => {
    const { pathname } = new URL(input, 'http://localhost');
    if (pathname === '/api/v1/project')
      return new Response(JSON.stringify({ git: { path_with_namespace: 'kitefin/camera-isp' }, qatools_config: { project: { reference_branch: 'main' } } }));
    if (pathname.startsWith('/api/v1/commits'))
      return new Response('[]');
    return new Response('{}');
  }));
});
afterEach(() => vi.unstubAllGlobals());

// Hovering an item opens its submenu, in a portal, after a delay. We wait for the submenu with a cheap text query, then
// query roles inside it: *ByRole computes the accessible name of every element of the sidebar, ~300ms per query in
// jsdom, so findByRole on the whole page, retried until the submenu shows, could take more than its 1s.
const hoverSubmenu = async (item, entry) => {
  fireEvent.mouseEnter(item);
  return within((await screen.findByText(entry)).closest('.bp6-menu'));
};

const renderSider = pathname => {
  act(() => history.replace(pathname));
  return renderWithProviders(<HistoryRouter history={history}><Page/></HistoryRouter>, {
    user: { is_logged: false },
    siteConfig: { login_required: false },
  });
};


test("on Trends, the branch's commits and Trends are a click away, without reloading the app", async () => {
  renderSider('/kitefin/camera-isp/trends/feature/denoise');
  const history_link = await screen.findByRole('menuitem', { name: /Trends/ });
  expect(history_link).toHaveAttribute('href', '/kitefin/camera-isp/trends/feature/denoise');
  expect(history_link).toHaveClass('bp6-active');

  const branch_link = screen.getByRole('menuitem', { name: /feature\/denoise/ });
  expect(branch_link).toHaveAttribute('href', '/kitefin/camera-isp/commits/feature/denoise');
  const not_prevented = fireEvent.click(branch_link);
  expect(not_prevented).toBe(false);
  expect(window.location.pathname).toBe('/kitefin/camera-isp/commits/feature/denoise');
});

test('ctrl+click still lets the browser open a new tab', async () => {
  renderSider('/kitefin/camera-isp/commits');
  const history_link = await screen.findByRole('menuitem', { name: /Trends/ });
  // the project's reference branch
  await vi.waitFor(() => expect(history_link).toHaveAttribute('href', '/kitefin/camera-isp/trends/main'));
  expect(fireEvent.click(history_link, { ctrlKey: true })).toBe(true);
  expect(window.location.pathname).toBe('/kitefin/camera-isp/commits');
});


test("on a commit, the results views are links: a click switches view in the app, ctrl+click opens a new tab", async () => {
  renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
  const logs = await screen.findByRole('menuitem', { name: /Logs/ });
  expect(logs).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=logs');
  expect(fireEvent.click(logs, { ctrlKey: true })).toBe(true);
  expect(window.location.search).toBe('?batch=nightly');
  expect(fireEvent.click(logs)).toBe(false);
  expect(window.location.search).toBe('?batch=nightly&selected_views=logs');
  await vi.waitFor(() => expect(screen.getByRole('menuitem', { name: /Logs/ })).toHaveClass('bp6-active'));
  // the default view drops from the URL: without visualizations nor metrics, the runs' files
  expect(screen.getByRole('menuitem', { name: /Output Files/ })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
});

test("the metrics views are one entry: it opens the last one used, and lists them all on hover", async () => {
  act(() => usePrefsStore.setState({ metricsView: 'table-compare' }));
  renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
  const item = await screen.findByRole('menuitem', { name: /^Metrics/ });
  const link = item.closest('a') ?? item.querySelector('a');
  expect(link).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=table-compare');
  expect(screen.queryByRole('menuitem', { name: 'Metrics Table' })).toBeNull();
  const submenu = await hoverSubmenu(item, 'Metrics Table');
  const table = submenu.getByRole('menuitem', { name: 'Metrics Table' });
  expect(submenu.getByRole('menuitem', { name: 'Summary' })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=summary');
  expect(fireEvent.click(table)).toBe(false);
  expect(window.location.search).toBe('?batch=nightly&selected_views=table-kpi');
  expect(usePrefsStore.getState().metricsView).toBe('table-kpi');
  act(() => usePrefsStore.setState({ metricsView: 'summary' }));
});

describe('the Admin menu', () => {
  // Items with a submenu are the submenu's target, around their link
  const link = item => item.closest('a') ?? item.querySelector('a');
  const admin = async () => link(await screen.findByRole('menuitem', { name: /^Admin/ }));
  // its pages are in a submenu, that opens on hover
  const open = async () => {
    const submenu = await hoverSubmenu(screen.getByRole('menuitem', { name: /^Admin/ }), 'Quality gate');
    return { access: submenu.getByRole('menuitem', { name: 'Access' }), gate: submenu.getByRole('menuitem', { name: 'Quality gate' }) };
  };

  test('links to the Access page, and lists the Admin pages on hover', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const item = await admin();
    expect(item).toHaveAttribute('href', '/kitefin/camera-isp/access');
    expect(item).not.toHaveClass('bp6-active');
    expect(screen.queryByRole('menuitem', { name: 'Quality gate' })).toBeNull();
    const { access, gate } = await open();
    expect(access).toHaveAttribute('href', '/kitefin/camera-isp/access');
    expect(gate).toHaveAttribute('href', '/kitefin/camera-isp/admin/gate');
    expect(access).not.toHaveClass('bp6-active');
    // without reloading the app
    expect(fireEvent.click(gate)).toBe(false);
    expect(window.location.pathname).toBe('/kitefin/camera-isp/admin/gate');
  });

  test('a click on Admin opens the Access page', async () => {
    renderSider('/kitefin/camera-isp/commits');
    expect(fireEvent.click(await admin())).toBe(false);
    expect(window.location.pathname).toBe('/kitefin/camera-isp/access');
  });

  test('on the Quality gate page, the project menu stays, with Admin and its page highlighted', async () => {
    renderSider('/kitefin/camera-isp/admin/gate');
    expect(await admin()).toHaveClass('bp6-active');
    const { access, gate } = await open();
    expect(gate).toHaveClass('bp6-active');
    expect(access).not.toHaveClass('bp6-active');
    // the branch's commits are a link, like on the Access page
    const branch = await screen.findByRole('menuitem', { name: 'main' });
    expect(branch).toHaveAttribute('href', '/kitefin/camera-isp/commits/main');
    expect(branch).not.toHaveClass('bp6-active');
    expect(screen.getByRole('menuitem', { name: /Trends/ })).not.toHaveClass('bp6-active');
  });

  test('on the Access page, Admin and Access are highlighted', async () => {
    renderSider('/kitefin/camera-isp/access');
    expect(await admin()).toHaveClass('bp6-active');
    const { access, gate } = await open();
    expect(access).toHaveClass('bp6-active');
    expect(gate).not.toHaveClass('bp6-active');
  });
});

describe('Data: Inputs and Collections under one entry', () => {
  const pinned = { id: 7, project: 'kitefin/camera-isp', name: 'night/hard-cases', ref: 'night/hard-cases', latest_version: 2, size: 3, pinned: true, pinned_for: [{ id: null, name: null }], favorite: false };
  const other = { ...pinned, id: 8, name: 'day', ref: 'day', pinned: false, pinned_for: [] };
  beforeEach(() => {
    const fetch = globalThis.fetch;
    vi.stubGlobal('fetch', vi.fn(async (input, init) => {
      const { pathname } = new URL(input, 'http://localhost');
      if (pathname === '/api/v1/collections')
        return new Response(JSON.stringify({ collections: [pinned, other] }));
      return fetch(input, init);
    }));
  });
  const entries = async () => ({
    inputs: await screen.findByRole('menuitem', { name: /^Inputs/ }),
    collections: await screen.findByRole('menuitem', { name: /^Collections/ }),
    data: await screen.findByRole('menuitem', { name: 'Data' }),
  });

  test('Collections links to its page, with the pinned and favorite collections under it', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const { data, inputs, collections } = await entries();
    // Data opens its first page, and comes before its pages
    expect(data).toHaveAttribute('href', '/kitefin/camera-isp/inputs');
    expect(data.compareDocumentPosition(inputs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(inputs).toHaveAttribute('href', '/kitefin/camera-isp/inputs');
    expect(collections).toHaveAttribute('href', '/kitefin/camera-isp/collections');
    expect(collections).not.toHaveClass('bp6-active');
    // right after Inputs
    expect(inputs.compareDocumentPosition(collections) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const pinned_item = await screen.findByRole('menuitem', { name: 'night / hard-cases' });
    expect(pinned_item).toHaveAttribute('href', '/kitefin/camera-isp/collections/7');
    expect(screen.queryByRole('menuitem', { name: 'day' })).toBeNull();
    expect(fireEvent.click(collections)).toBe(false);
    expect(window.location.pathname).toBe('/kitefin/camera-isp/collections');
  });

  test('active on the Collections page and on a collection, Inputs on the Inputs page', async () => {
    const { unmount } = renderSider('/kitefin/camera-isp/collections');
    let found = await entries();
    expect(found.collections).toHaveClass('bp6-active');
    expect(found.inputs).not.toHaveClass('bp6-active');
    unmount();

    const second = renderSider('/kitefin/camera-isp/collections/7');
    found = await entries();
    expect(found.collections).toHaveClass('bp6-active');
    expect(found.inputs).not.toHaveClass('bp6-active');
    expect(await screen.findByRole('menuitem', { name: 'night / hard-cases' })).toHaveClass('bp6-active');
    second.unmount();

    renderSider('/kitefin/camera-isp/inputs');
    found = await entries();
    expect(found.inputs).toHaveClass('bp6-active');
    expect(found.collections).not.toHaveClass('bp6-active');
    // the pages say where you are, not their heading
    expect(found.data).not.toHaveClass('bp6-active');
  });

  test("not on a commit's page: collections are the project's", async () => {
    renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
    expect(await screen.findByRole('menuitem', { name: /Milestones/ })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /^Collections/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: 'Data' })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: 'night / hard-cases' })).toBeNull();
  });
});

describe('the Code menu', () => {
  const project_data = { data: { git: { web_url: 'https://github.com/kitefin/monorepo', path_with_namespace: 'kitefin/monorepo' } } };
  const commit = { id: '0123456789abcdef', branch: 'feature/x' };
  const open = () => fireEvent.mouseEnter(screen.getByRole('menuitem', { name: /Code/ }));
  const href = name => {
    const item = screen.getByRole('menuitem', { name });
    return (item.closest('a') ?? item.querySelector('a'))?.getAttribute('href');
  };

  test("on a commit page, links to the commit, its files, its subproject's folder, its branch and the repository", async () => {
    const { Menu } = await import('@blueprintjs/core');
    const { CodeMenu } = await import('../AppSider');
    renderWithProviders(<Menu><CodeMenu project="kitefin/monorepo/isp" project_data={project_data} commit={commit} branch={commit.branch}/></Menu>);
    // a click goes to the subproject's folder at the commit
    expect(href(/^Code/)).toBe('https://github.com/kitefin/monorepo/tree/0123456789abcdef/isp');
    open();
    await screen.findByRole('menuitem', { name: /Changes in 01234567/ });
    expect(href(/Changes in/)).toBe('https://github.com/kitefin/monorepo/commit/0123456789abcdef');
    expect(href(/Files at/)).toBe('https://github.com/kitefin/monorepo/tree/0123456789abcdef');
    expect(href(/isp on feature\/x/)).toBe('https://github.com/kitefin/monorepo/tree/feature/x/isp');
    expect(href(/Commits on feature\/x/)).toBe('https://github.com/kitefin/monorepo/commits/feature/x');
    expect(href(/Repository/)).toBe('https://github.com/kitefin/monorepo');
  });

  test('on a branch, links to its files and commits', async () => {
    const { Menu } = await import('@blueprintjs/core');
    const { CodeMenu } = await import('../AppSider');
    renderWithProviders(<Menu><CodeMenu project="kitefin/monorepo" project_data={project_data} branch="main"/></Menu>);
    expect(href(/^Code/)).toBe('https://github.com/kitefin/monorepo');
    open();
    await screen.findByRole('menuitem', { name: /Files on main/ });
    expect(screen.queryByRole('menuitem', { name: /Changes in/ })).toBeNull();
  });
});

describe('collapsing', () => {
  afterEach(() => {
    usePrefsStore.setState({ siderCollapsed: false });
    document.documentElement.style.removeProperty('--qa-sider-width');
  });

  test('collapses to icons and back, remembers it, and gives the page its width', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const nav = await screen.findByRole('navigation');
    expect(nav).not.toHaveClass('collapsed');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Collapse the sidebar' }));
    expect(nav).toHaveClass('collapsed');
    expect(usePrefsStore.getState().siderCollapsed).toBe(true);
    expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('48px');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Expand the sidebar' }));
    expect(nav).not.toHaveClass('collapsed');
    expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('200px');
  });

  test('Ctrl+\\ toggles it, but not while typing', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const nav = await screen.findByRole('navigation');
    fireEvent.keyDown(window, { key: '\\', ctrlKey: true });
    expect(nav).toHaveClass('collapsed');
    const input = document.createElement('input');
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: '\\', ctrlKey: true });
    expect(nav).toHaveClass('collapsed');
    input.remove();
    fireEvent.keyDown(window, { key: '\\', metaKey: true });
    expect(nav).not.toHaveClass('collapsed');
  });
});

// History was Trends' name: its links keep working
test("old links to History open Trends", async () => {
  renderSider('/kitefin/camera-isp/history/main');
  expect(await screen.findByRole('menuitem', { name: /Trends/ })).toHaveClass('bp6-active');
});
