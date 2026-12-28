/**
 * The sidebar shows the project's navigation on commit lists and on the Trends page.
 * Run with: cd webapp && npm test -- AppSider.test
 */
import { act, fireEvent, screen, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import AppSider from '../sider/AppSider';
import { ComparisonProvider } from '../comparison/useComparison';
import { history, matchRoutes, RouteMatch } from '../router';
import { routes } from '../routes';
import { renderWithProviders } from '../test-utils';
import { usePrefsStore } from '../stores/prefs';
import { narrow_window_placeholder, narrow_window_query, phone_window_placeholder, phone_window_query, with_narrow_window_query } from '../narrowWindow';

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

// An entry's caret (a disclosure button) shows its pages in a panel next to it, on click. We wait for the panel with a
// cheap text query, then query roles inside it: *ByRole computes the accessible name of every element of the sidebar,
// ~300ms per query in jsdom, so findByRole on the whole page, retried until the panel shows, could take long.
const openPanel = async (button, entry) => {
  expect(button).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(button);
  expect(button).toHaveAttribute('aria-expanded', 'true');
  return within((await screen.findByText(entry)).closest('.qa-nav-panel'));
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
  const history_link = await screen.findByRole('link', { name: /Trends/ });
  expect(history_link).toHaveAttribute('href', '/kitefin/camera-isp/trends/feature/denoise');
  expect(history_link).toHaveClass('bp6-active');

  const branch_link = screen.getByRole('link', { name: /feature\/denoise/ });
  expect(branch_link).toHaveAttribute('href', '/kitefin/camera-isp/commits/feature/denoise');
  const not_prevented = fireEvent.click(branch_link);
  expect(not_prevented).toBe(false);
  expect(window.location.pathname).toBe('/kitefin/camera-isp/commits/feature/denoise');
});

test('ctrl+click still lets the browser open a new tab', async () => {
  renderSider('/kitefin/camera-isp/commits');
  const history_link = await screen.findByRole('link', { name: /Trends/ });
  // the project's reference branch
  await vi.waitFor(() => expect(history_link).toHaveAttribute('href', '/kitefin/camera-isp/trends/main'));
  expect(fireEvent.click(history_link, { ctrlKey: true })).toBe(true);
  expect(window.location.pathname).toBe('/kitefin/camera-isp/commits');
});


test("on a commit, the results views are links: a click switches view in the app, ctrl+click opens a new tab", async () => {
  renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
  const logs = await screen.findByRole('link', { name: /Logs/ });
  expect(logs).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=logs');
  expect(fireEvent.click(logs, { ctrlKey: true })).toBe(true);
  expect(window.location.search).toBe('?batch=nightly');
  expect(fireEvent.click(logs)).toBe(false);
  expect(window.location.search).toBe('?batch=nightly&selected_views=logs');
  await vi.waitFor(() => expect(screen.getByRole('link', { name: /Logs/ })).toHaveClass('bp6-active'));
  // the default view drops from the URL: without visualizations nor metrics, the runs' files
  expect(screen.getByRole('link', { name: /Output files/ })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
});

test("on a commit, the way back to its branch's commits comes first, and the Run section has the views to run tests", async () => {
  renderSider('/kitefin/camera-isp/commit/0123456789abcdef');
  // the commit has no branch here: the project's reference branch
  const back = await screen.findByRole('link', { name: 'Commits on main' });
  expect(back).toHaveAttribute('href', '/kitefin/camera-isp/commits/main');
  expect(screen.getByText('Run')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Test lists' })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?selected_views=test-lists');
  expect(screen.getByRole('link', { name: 'Run tests / tuning' })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?selected_views=tuning');
  expect(fireEvent.click(back)).toBe(false);
  expect(window.location.pathname).toBe('/kitefin/camera-isp/commits/main');
});

test("the metrics views are one entry: it opens the last one used, and its caret lists them all", async () => {
  // saved before views were renamed: read as metrics-diff
  act(() => usePrefsStore.setState({ metricsView: 'table-compare' }));
  renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
  const link = await screen.findByRole('link', { name: /^Metrics/ });
  expect(link).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=metrics-diff');
  expect(screen.queryByRole('link', { name: 'Metrics table' })).toBeNull();
  const submenu = await openPanel(screen.getByRole('button', { name: 'Metrics views' }), 'Metrics table');
  const table = submenu.getByRole('link', { name: 'Metrics table' });
  expect(submenu.getByRole('link', { name: 'Summary' })).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=summary');
  expect(fireEvent.click(table)).toBe(false);
  expect(window.location.search).toBe('?batch=nightly&selected_views=metrics-table');
  expect(usePrefsStore.getState().metricsView).toBe('metrics-table');
  act(() => usePrefsStore.setState({ metricsView: 'summary' }));
});

describe('the Admin menu', () => {
  const admin = () => screen.findByRole('link', { name: /^Admin/ });
  // its pages are in a panel, that its caret opens
  const open = async () => {
    const submenu = await openPanel(screen.getByRole('button', { name: 'Admin pages' }), 'Quality');
    return { access: submenu.getByRole('link', { name: 'Access' }), gate: submenu.getByRole('link', { name: 'Quality' }) };
  };

  test('links to the Access page, and its caret lists the Admin pages', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const item = await admin();
    expect(item).toHaveAttribute('href', '/kitefin/camera-isp/access');
    expect(item).not.toHaveClass('bp6-active');
    expect(screen.queryByRole('link', { name: 'Quality' })).toBeNull();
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

  test('on the Quality page, the project menu stays, with Admin and its page highlighted', async () => {
    renderSider('/kitefin/camera-isp/admin/gate');
    expect(await admin()).toHaveClass('bp6-active');
    const { access, gate } = await open();
    expect(gate).toHaveClass('bp6-active');
    expect(access).not.toHaveClass('bp6-active');
    // the branch's commits are a link, like on the Access page
    const branch = await screen.findByRole('link', { name: 'main' });
    expect(branch).toHaveAttribute('href', '/kitefin/camera-isp/commits/main');
    expect(branch).not.toHaveClass('bp6-active');
    expect(screen.getByRole('link', { name: /Trends/ })).not.toHaveClass('bp6-active');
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
    inputs: await screen.findByRole('link', { name: /^Inputs/ }),
    collections: await screen.findByRole('link', { name: /^Collections/ }),
    data: await screen.findByRole('link', { name: 'Data' }),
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
    const pinned_item = await screen.findByRole('link', { name: 'night / hard-cases' });
    expect(pinned_item).toHaveAttribute('href', '/kitefin/camera-isp/collections/7');
    expect(screen.queryByRole('link', { name: 'day' })).toBeNull();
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
    expect(await screen.findByRole('link', { name: 'night / hard-cases' })).toHaveClass('bp6-active');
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
    expect(await screen.findByRole('button', { name: /Milestones/ })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /^Collections/ })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Data' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'night / hard-cases' })).toBeNull();
  });
});

describe('the Code menu', () => {
  const project_data = { data: { git: { web_url: 'https://github.com/kitefin/monorepo', path_with_namespace: 'kitefin/monorepo' } } };
  const commit = { id: '0123456789abcdef', branch: 'feature/x' };
  const open = () => fireEvent.click(screen.getByRole('button', { name: 'More links to the code' }));
  const href = name => screen.getByRole('link', { name }).getAttribute('href');

  test("on a commit page, links to the commit, its files, its subproject's folder, its branch and the repository", async () => {
    const { NavList } = await import('../components/SiderNav');
    const { CodeMenu } = await import('../sider/CodeMenu');
    renderWithProviders(<NavList><CodeMenu project="kitefin/monorepo/isp" project_data={project_data} commit={commit} branch={commit.branch}/></NavList>);
    // a click goes to the subproject's folder at the commit
    expect(href(/^Code/)).toBe('https://github.com/kitefin/monorepo/tree/0123456789abcdef/isp');
    open();
    await screen.findByRole('link', { name: /Changes in 01234567/ });
    expect(href(/Changes in/)).toBe('https://github.com/kitefin/monorepo/commit/0123456789abcdef');
    expect(href(/Files at/)).toBe('https://github.com/kitefin/monorepo/tree/0123456789abcdef');
    expect(href(/isp on feature\/x/)).toBe('https://github.com/kitefin/monorepo/tree/feature/x/isp');
    expect(href(/Commits on feature\/x/)).toBe('https://github.com/kitefin/monorepo/commits/feature/x');
    expect(href(/Repository/)).toBe('https://github.com/kitefin/monorepo');
  });

  test('on a branch, links to its files and commits', async () => {
    const { NavList } = await import('../components/SiderNav');
    const { CodeMenu } = await import('../sider/CodeMenu');
    renderWithProviders(<NavList><CodeMenu project="kitefin/monorepo" project_data={project_data} branch="main"/></NavList>);
    expect(href(/^Code/)).toBe('https://github.com/kitefin/monorepo');
    open();
    await screen.findByRole('link', { name: /Files on main/ });
    expect(screen.queryByRole('link', { name: /Changes in/ })).toBeNull();
  });
});

describe("the commit's artifacts", () => {
  test('are in the Code menu, and in the sidebar while they are shown', async () => {
    renderSider('/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly');
    await screen.findByRole('link', { name: 'Output files' });
    expect(screen.queryByRole('link', { name: 'Artifacts' })).toBeNull();
    const menu = await openPanel(screen.getByRole('button', { name: 'More links to the code' }), "The commit's artifacts");
    const link = menu.getByRole('link', { name: "The commit's artifacts" });
    expect(link).toHaveAttribute('href', '/kitefin/camera-isp/commit/0123456789abcdef?batch=nightly&selected_views=artifacts');
    expect(fireEvent.click(link)).toBe(false);
    expect(await screen.findByRole('link', { name: 'Artifacts' })).toHaveAttribute('aria-current', 'page');
  });

  test('have their own entry when the code has no web page', async () => {
    const { NavList } = await import('../components/SiderNav');
    const { CodeMenu } = await import('../sider/CodeMenu');
    const artifacts = in_menu => <li>{in_menu ? 'in the menu' : 'alone'}</li>;
    renderWithProviders(<NavList><CodeMenu project="a" project_data={{ data: { git: { web_url: 'https://git.example/a' } } }} commit={{ id: '0123456789abcdef' }} artifacts={artifacts}/></NavList>);
    expect(screen.getByText('alone')).toBeInTheDocument();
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
    const collapse = screen.getByRole('button', { name: 'Collapse the sidebar' });
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(collapse);
    expect(nav).toHaveClass('collapsed');
    expect(usePrefsStore.getState().siderCollapsed).toBe(true);
    expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('48px');
    fireEvent.click(screen.getByRole('button', { name: 'Expand the sidebar' }));
    expect(nav).not.toHaveClass('collapsed');
    expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('200px');
  });

  describe('narrow windows', () => {
    // a window whose width we change: matchMedia answers our query, and tells its listeners when it changes
    let narrow, listeners, matchMedia;
    const resize = to_narrow => act(() => {
      narrow = to_narrow;
      for (const listener of listeners) listener({ matches: narrow, media: narrow_window_query });
    });
    beforeEach(() => {
      narrow = true;
      listeners = new Set();
      matchMedia = window.matchMedia;
      window.matchMedia = query => ({
        get matches() { return query === narrow_window_query && narrow; },
        media: query,
        addEventListener: (_, listener) => listeners.add(listener),
        removeEventListener: (_, listener) => listeners.delete(listener),
      });
    });
    afterEach(() => { window.matchMedia = matchMedia; });

    const expand = async () => {
      const nav = await screen.findByRole('navigation');
      expect(nav).toHaveClass('collapsed');
      fireEvent.click(screen.getByRole('button', { name: 'Expand the sidebar' }));
      expect(nav).not.toHaveClass('collapsed');
      return nav;
    };

    test('it starts collapsed, expanded it covers the page, and what people chose for wide windows stays', async () => {
      renderSider('/kitefin/camera-isp/commits');
      const nav = await expand();
      expect(nav).toHaveClass('overlay');
      // the page keeps the room of the icons
      expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('48px');
      expect(usePrefsStore.getState().siderCollapsed).toBe(false);
      fireEvent.click(screen.getByRole('button', { name: 'Collapse the sidebar' }));
      expect(nav).toHaveClass('collapsed');
      expect(nav).not.toHaveClass('overlay');
      expect(usePrefsStore.getState().siderCollapsed).toBe(false);
    });

    test('a click outside it, a link in it, or Esc collapses it; a click on a button in it does not', async () => {
      renderSider('/kitefin/camera-isp/commits');
      const outside = document.createElement('div');
      document.body.appendChild(outside);
      try {
        let nav = await expand();
        fireEvent.pointerDown(within(nav).getByRole('button', { name: 'Collapse the sidebar' }).closest('li'));
        expect(nav).not.toHaveClass('collapsed');
        fireEvent.pointerDown(outside);
        expect(nav).toHaveClass('collapsed');

        nav = await expand();
        fireEvent.keyDown(window, { key: 'Escape' });
        expect(nav).toHaveClass('collapsed');

        nav = await expand();
        fireEvent.click(await within(nav).findByRole('link', { name: /^Trends/ }));
        expect(nav).toHaveClass('collapsed');
      } finally {
        outside.remove();
      }
    });

    test('crossing the width collapses it, and wide windows get back what people chose', async () => {
      usePrefsStore.setState({ siderCollapsed: false });
      renderSider('/kitefin/camera-isp/commits');
      const nav = await expand();
      resize(false);
      expect(nav).not.toHaveClass('collapsed');
      expect(nav).not.toHaveClass('overlay');
      expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('200px');
      // collapsed on the wide window: kept
      fireEvent.click(screen.getByRole('button', { name: 'Collapse the sidebar' }));
      expect(usePrefsStore.getState().siderCollapsed).toBe(true);
      resize(true);
      expect(nav).toHaveClass('collapsed');
      fireEvent.click(screen.getByRole('button', { name: 'Expand the sidebar' }));
      // the window gets wider while it's expanded over the page: what people chose comes back
      resize(false);
      expect(nav).toHaveClass('collapsed');
      expect(nav).not.toHaveClass('overlay');
      // ...and narrow again, it starts collapsed
      usePrefsStore.setState({ siderCollapsed: false });
      resize(true);
      expect(nav).toHaveClass('collapsed');
      expect(usePrefsStore.getState().siderCollapsed).toBe(false);
    });
  });

  describe('phones', () => {
    // a phone's window: narrow, and narrower still
    let matchMedia;
    beforeEach(() => {
      matchMedia = window.matchMedia;
      window.matchMedia = query => ({
        matches: query === narrow_window_query || query === phone_window_query,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      });
    });
    afterEach(() => { window.matchMedia = matchMedia; });

    test('it takes no room: a menu button opens it over the page, a link in it closes it', async () => {
      renderSider('/kitefin/camera-isp/commits');
      const menu = await screen.findByRole('button', { name: 'Navigation' });
      const nav = document.getElementById('qa-sider');
      expect(nav).toHaveClass('phone-closed');
      expect(document.documentElement.style.getPropertyValue('--qa-sider-width')).toBe('0px');
      expect(menu).toHaveAttribute('aria-controls', 'qa-sider');
      fireEvent.click(menu);
      expect(nav).not.toHaveClass('phone-closed');
      expect(nav).toHaveClass('overlay');
      // keyboards continue in it
      expect(nav).toHaveFocus();
      expect(screen.queryByRole('button', { name: 'Navigation' })).not.toBeInTheDocument();
      fireEvent.click(await within(nav).findByRole('link', { name: /^Trends/ }));
      expect(nav).toHaveClass('phone-closed');
      expect(screen.getByRole('button', { name: 'Navigation' })).toBeInTheDocument();
    });
  });

  test("index.html collapses it on narrow windows before the first paint, with the app's query", async () => {
    const { readFileSync } = await import('node:fs');
    const { join } = await import('node:path');
    const html = readFileSync(join(import.meta.dirname, '../../index.html'), 'utf8');
    expect(html).toContain(`window.matchMedia('${narrow_window_placeholder}')`);
    const built = with_narrow_window_query(html);
    expect(built).toContain(`window.matchMedia('${narrow_window_query}')`);
    expect(built).not.toContain(narrow_window_placeholder);
    // none on phones
    expect(html).toContain(`window.matchMedia('${phone_window_placeholder}')`);
    expect(built).toContain(`window.matchMedia('${phone_window_query}')`);
    expect(built).not.toContain(phone_window_placeholder);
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

describe('Integrations', () => {
  const integrations = [
    ...['Docs', 'Wiki', 'Dashboard', 'Artifacts', 'Coverage'].map(text => ({ text, href: `https://example.com/${text.toLowerCase()}` })),
    { text: 'Tools', sub: [{ text: 'Profiler', href: 'https://example.com/profiler' }] },
  ];
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async input => {
      const { pathname } = new URL(input, 'http://localhost');
      if (pathname === '/api/v1/project')
        return new Response(JSON.stringify({ qatools_config: { project: { reference_branch: 'main' }, integrations } }));
      if (pathname.startsWith('/api/v1/commits'))
        return new Response('[]');
      return new Response('{}');
    }));
  });

  test('a click shows them, the search filters them, Escape hides them', async () => {
    renderSider('/kitefin/camera-isp/commits');
    const button = await screen.findByRole('button', { name: /^Integrations/ });
    const panel = await openPanel(button, 'Wiki');
    expect(panel.getByRole('link', { name: 'Wiki' })).toHaveAttribute('href', 'https://example.com/wiki');
    fireEvent.change(panel.getByRole('textbox', { name: 'Search integrations' }), { target: { value: 'prof' } });
    // the parents of matches stay, to expand
    expect(panel.queryByRole('link', { name: 'Wiki' })).toBeNull();
    const tools = panel.getByRole('button', { name: /^Tools/ });
    expect(panel.queryByRole('link', { name: 'Profiler' })).toBeNull();
    fireEvent.click(tools);
    expect(tools).toHaveAttribute('aria-expanded', 'true');
    expect(panel.getByRole('link', { name: 'Profiler' })).toHaveAttribute('href', 'https://example.com/profiler');
    fireEvent.keyDown(button, { key: 'Escape' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
  });
});

// History was Trends' name: its links keep working
test("old links to History open Trends", async () => {
  renderSider('/kitefin/camera-isp/history/main');
  expect(await screen.findByRole('link', { name: /Trends/ })).toHaveClass('bp6-active');
});
