// Loads the main pages against a mocked API, fails on any runtime error.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const commit = {
  id: 'abc123', hexsha: 'abc123', project_id: project, branch: 'master',
  committer_name: 'Alice', message: 'Hello world',
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  // no runs yet (with runs, then without batches, it's a commit whose batches were deleted)
  latest_output_datetime: null,
  batches: {}, data: {}, parents: [],
};

// Longest matching prefix wins
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { id: project, data: { qatools_config: {} }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
  // the project's data, unwrapped
  '/api/v1/project': { qatools_config: {} },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commits': [commit],
  '/api/v1/commit-counts': { all: 1, mine: 1, without_ci: 0 },
  '/api/v1/batches': [],
  '/api/v1/commit': commit,
};

test.beforeEach(async ({ page }, testInfo) => {
  testInfo.errors_seen = [];
  page.on('console', msg => msg.type() === 'error' && testInfo.errors_seen.push(msg.text()));
  page.on('pageerror', error => testInfo.errors_seen.push(error.message));
  // The icons the code names come with it (webapp/blueprintIcons.js): an icon that needs the loader shows late
  page.on('request', request => /blueprint-icons-loader/.test(request.url()) && testInfo.errors_seen.push(`an icon loaded after the page showed: ${request.url()}`));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
});

// Playwright needs a destructuring pattern for the fixtures, even when we use none
// oxlint-disable-next-line no-empty-pattern
test.afterEach(async ({}, testInfo) => {
  expect(testInfo.errors_seen, 'errors in the browser console').toEqual([]);
});

const pages = [
  { name: 'projects list', path: '/', text: 'projects' },
  { name: 'commits list', path: `/${project}/commits`, text: 'Hello world' },
  { name: 'commit results', path: `/${project}/commit/abc123`, text: 'No results for this commit yet' },
  { name: 'trends', path: `/${project}/trends/master`, text: 'Performance over time' },
  { name: 'trends, by its old name', path: `/${project}/history/master`, text: 'Performance over time' },
];

for (const { name, path, text } of pages) {
  test(name, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByText('Alice').first()).toBeVisible();
    await expect(page.getByText(text).first()).toBeVisible();
    await expect(page.getByRole('heading', { name: /crashed/ })).toHaveCount(0);
    await page.waitForLoadState('networkidle');
  });
}

// A page that crashes, here on a commit whose batch's label isn't a string, shows an error page instead of a blank app,
// and the app works again on the next page
test('crashes are caught, and users get back', async ({ page }, testInfo) => {
  await page.route(url => /^\/api\/v1\/commit\/?$/.test(url.pathname), route => route.fulfill({ json: { ...commit, batches: { default: { id: 1, label: 42, outputs: {}, data: {} } } } }));
  await page.goto(`/${project}/commit/abc123?token=secret`);
  await expect(page.getByRole('heading', { name: 'This page crashed' })).toBeVisible();
  // without Sentry, users report it themselves, without the URL's secrets
  const report = page.getByRole('button', { name: 'Report the problem' });
  expect(decodeURIComponent(await report.getAttribute('href'))).toContain('token=[Filtered]');
  await page.getByRole('button', { name: 'All projects' }).click();
  await expect(page).toHaveURL(/\/projects$/);
  await expect(page.getByRole('heading', { name: 'This page crashed' })).toHaveCount(0);
  await expect(page.getByPlaceholder('Filter projects...')).toBeVisible();
  // React logs the errors that boundaries catch (Firefox's message is the error itself: Playwright doesn't say its text)
  // (#520: React rendered again synchronously before the boundary caught it)
  testInfo.errors_seen = testInfo.errors_seen.filter(message => !/reading 'match'|\.match is not a function|React error #520|able to recover|^JSHandle@object$/.test(message));
});

// Explore: groups, subprojects, quiet ones, and the sparklines, at phone width too
test('explore', async ({ page }) => {
  const recent = new Date(Date.now() - 2 * 24 * 3600 * 1000).toISOString();
  const used = { data: { qatools_config: { project: { name: 'x', description: 'A project with a rather long description that wraps on phones' } } }, latest_commit_datetime: recent, total_commits: 3, latest_human_activity: recent, views_90d: 1, my_last_view: null, activity: Array.from({ length: 30 }, (_, i) => i % 7) };
  const ci_only = { ...used, latest_human_activity: null, views_90d: 0, activity: null };
  const projects = { 'kitefin/k3': used, 'kitefin/k3/denoise': used, 'kitefin/k3/ci-a': ci_only, 'kitefin/k5': used, 'old/one': ci_only, 'old/two': ci_only };
  await page.route('**/api/v1/projects**', route => route.fulfill({ json: projects }));
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/projects');
    await expect(page.getByRole('heading', { name: 'k5' })).toBeVisible();
    await page.getByRole('button', { name: '2 subprojects' }).click();
    await expect(page.getByRole('heading', { name: 'denoise' })).toBeVisible();
    await expect(page.getByText('2 quiet projects')).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `width ${width}`).toBeLessThanOrEqual(0);
    await page.evaluate(() => localStorage.clear());
  }
  await page.waitForLoadState('networkidle');
});

// URLs of projects that don't exist (e.g. typos) get a 404 page, at phone width too, not an empty project
test('page not found', async ({ page }, testInfo) => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/v1/project?**', route => new URL(route.request().url()).searchParams.get('project') === project
    ? route.fallback()
    : route.fulfill({ status: 404, json: { error: 'There is no project.' } }));
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`/${project}/typo/commits`);
    await expect(page.getByRole('heading', { name: '404 Page not found' })).toBeVisible();
    await expect(page.getByRole('button', { name: `Open ${project}` })).toBeVisible();
    // the wipe's divider follows the pointer
    const stage = page.getByRole('separator', { name: 'Wipe' }).locator('..');
    const box = await stage.boundingBox();
    await page.mouse.click(box.x + box.width / 4, box.y + box.height / 2);
    await expect(page.getByRole('separator', { name: 'Wipe' })).toHaveAttribute('aria-valuenow', '25');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `width ${width}`).toBeLessThanOrEqual(0);
  }
  await page.waitForLoadState('networkidle');
  // the browser logs the API's 404s
  testInfo.errors_seen = testInfo.errors_seen.filter(error => !error.includes('status of 404'));
});

// Home, for signed-in users: their batches and projects, in three columns, two, or one at phone width
test('home', async ({ page }) => {
  const recent = new Date(Date.now() - 3600 * 1000).toISOString();
  const batch = (id, label, extra) => ({ id, label, project, origin: 'webapp', user_name: 'alice', latest_output_datetime: recent, created_date: recent, data: {}, valid_outputs: 3, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, aggregated_metrics: {}, commit: { id: 'abc123', branch: 'master', message: 'Hello world' }, ...extra });
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '2099-12'));
  await page.route('**/api/v1/batches**', route => {
    const status = new URL(route.request().url()).searchParams.get('status');
    const batches = { pending: [batch(1, 'sweep', { pending_outputs: 5, running_outputs: 2 })], failed: [batch(2, 'tries', { failed_outputs: 2 })] }[status] ?? [batch(3, 'denoise')];
    return route.fulfill({ json: batches, headers: { 'X-Has-More': 'false' } });
  });
  await page.route('**/api/v1/projects**', route => route.fulfill({ json: { [project]: { data: { qatools_config: { project: { name: 'x' } } }, latest_commit_datetime: recent, total_commits: 3, my_latest_activity: recent, activity: Array.from({ length: 30 }, (_, i) => i % 5) } } }));
  for (const width of [1300, 900, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Running now' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Needs attention' })).toBeVisible();
    // rows lead with the commit's message, the batch's name next to it
    const recent_batches = page.getByRole('list', { name: 'Your recent batches' });
    await expect(recent_batches.getByRole('link', { name: 'Hello world' })).toHaveAttribute('href', /batch=denoise/);
    await expect(recent_batches.getByText('denoise', { exact: true })).toBeVisible();
    await expect(page.getByRole('list', { name: 'Your projects' }).getByRole('link', { name: project })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `width ${width}`).toBeLessThanOrEqual(0);
  }
  await page.waitForLoadState('networkidle');
});

// The command palette: from any page with the keyboard, to a project, then to one of its branches
test('command palette', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '2099-12'));
  await page.goto('/projects');
  await expect(page.getByPlaceholder('Filter projects...')).toBeVisible();
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Search QA-Board' });
  await expect(dialog.getByRole('combobox')).toBeFocused();
  await page.keyboard.type('repo');
  await expect(dialog.getByRole('option').first()).toContainText(project);
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`/${project}$`));
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await expect(dialog).toBeHidden();
  // "/" opens it too, and in a project it finds branches
  await page.keyboard.press('/');
  await page.keyboard.type('mast');
  await expect(dialog.getByRole('group', { name: /Branches/ }).getByRole('option', { name: /master/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`/${project}/commits/master$`));
  await page.waitForLoadState('networkidle');
});

// Signed-out visitors get Explore
test('explore at / when signed out', async ({ page }) => {
  await page.route('**/api/v1/user/me/', route => route.fulfill({ json: { is_authenticated: false } }));
  await page.goto('/');
  await expect(page.getByPlaceholder('Filter projects...')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Running now' })).toHaveCount(0);
  await page.waitForLoadState('networkidle');
});

// nginx serves files.html for folders under /s/, `vite preview` too (see vite.config.js)
test('file browser', async ({ page }) => {
  await page.route('**/s/**', route => {
    if (route.request().headers().accept !== 'application/json') return route.fallback();
    return route.fulfill({ json: { path: '/mnt/qaboard', truncated: false, entries: [
      { name: 'outputs', type: 'directory', mtime: 1790000000, owner: 'alice', mode: 'drwxr-xr-x' },
      { name: 'log.txt', type: 'file', size: 1234, mtime: 1790000000, owner: 'alice', mode: '-rw-r--r--' },
    ] } });
  });
  await page.goto('/s/mnt/qaboard/');
  await expect(page.getByText('Alice').first()).toBeVisible();
  await expect(page.getByRole('link', { name: 'log.txt', exact: true })).toHaveAttribute('href', '/s/mnt/qaboard/log.txt');
  await page.getByRole('link', { name: 'outputs/', exact: true }).click();
  await expect(page).toHaveURL(/\/s\/mnt\/qaboard\/outputs\/$/);
  await page.waitForLoadState('networkidle');
});

// The commit lists' date ranges are persisted (as JSON) in the browser's storage
test('switch to a branch seen in a previous session', async ({ page }) => {
  await page.goto(`/${project}/commits/master`);
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await page.goto(`/${project}/commits/develop`);
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await page.waitForTimeout(1500); // redux-persist writes are throttled
  await page.reload();
  await expect(page.getByText('Hello world').first()).toBeVisible();
  // the commit's branch tag
  await page.getByRole('link', { name: 'master', exact: true }).first().click();
  await expect(page).toHaveURL(new RegExp(`/${project}/commits/master`));
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await expect(page.getByRole('heading', { name: /crashed/ })).toHaveCount(0);
});

// The Trends page has the project's navigation too, and the sidebar navigates without reloading the app
test('trends page navigation', async ({ page }) => {
  // the "What's new" dialog would cover the sidebar
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.goto(`/${project}/commits/master`);
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await page.evaluate(() => { window.not_reloaded = true; });
  const nav = page.getByRole('navigation', { name: 'Navigation' });
  await nav.getByRole('link', { name: 'Trends', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/trends/master`));
  await expect(page.getByText('Performance over time')).toBeVisible();
  // a link to the git host, and a caret that shows other links
  await expect(nav.getByRole('link', { name: 'Code' })).toHaveAttribute('target', '_blank');
  await expect(nav.getByRole('button', { name: 'More links to the code' })).toHaveAttribute('aria-expanded', 'false');
  await expect(nav.getByRole('button', { name: 'Milestones' })).toBeVisible();
  // back to the branch's commits
  await nav.getByRole('link', { name: 'master', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/commits/master`));
  await expect(page.getByText('Hello world').first()).toBeVisible();
  expect(await page.evaluate(() => window.not_reloaded)).toBe(true);
  await page.waitForLoadState('networkidle');
});

// The sidebar's entries with pages show them next to it on click, in view: not off-screen on its left, nor cut off by
// it. They're disclosure buttons: plain links in a list, that the keyboard reaches next
test('sidebar panels open in view', async ({ page }) => {
  // the "What's new" dialog would cover the page
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  // a small laptop's window: the sidebar scrolls (narrower, it starts collapsed: see below)
  await page.setViewportSize({ width: 1280, height: 640 });
  await page.goto(`/${project}/commit/abc123`);
  const nav = page.getByRole('navigation', { name: 'Navigation' });
  const viewport = page.viewportSize();
  const expect_submenu_in_view = async (button, link_name) => {
    await expect(button).toHaveAttribute('aria-expanded', 'false');
    await button.click();
    await expect(button).toHaveAttribute('aria-expanded', 'true');
    const submenu = nav.locator('.qa-nav-panel').filter({ has: page.getByRole('link', { name: link_name }) });
    await expect(submenu).toBeVisible();
    // the entry, with its link and caret
    const item = button.locator('xpath=ancestor::li[1]');
    const item_box = await item.boundingBox();
    const box = await submenu.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(item_box.x + item_box.width - 1);
    expect(box.x + box.width).toBeLessThanOrEqual(viewport.width);
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(viewport.height);
    // toBeVisible ignores what the sidebar clips: each link must be what's under the mouse
    for (const link of await submenu.getByRole('link').all()) {
      await expect(link).toBeVisible();
      const hit = await link.evaluate(el => {
        const { x, y, width, height } = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(x + width / 2, y + height / 2));
      });
      expect(hit, `"${await link.textContent()}" can be seen and clicked`).toBe(true);
    }
    // the keyboard goes from the button into the panel, Escape goes back and closes it
    await button.focus();
    await page.keyboard.press('Tab');
    await expect(submenu.locator(':focus')).toHaveCount(1);
    await page.keyboard.press('Escape');
    await expect(submenu).toBeHidden();
    await expect(button).toBeFocused();
    await expect(button).toHaveAttribute('aria-expanded', 'false');
    // Enter and Space open it too, a click outside closes it
    await page.keyboard.press('Enter');
    await expect(submenu).toBeVisible();
    await page.mouse.click(viewport.width - 10, viewport.height / 2);
    await expect(submenu).toBeHidden();
    await button.focus();
    await page.keyboard.press(' ');
    await expect(submenu).toBeVisible();
    await page.keyboard.press(' ');
    await expect(submenu).toBeHidden();
  };
  // links to the commit on the git host
  await expect_submenu_in_view(nav.getByRole('button', { name: 'More links to the code' }), 'Repository');
  await expect_submenu_in_view(nav.getByRole('button', { name: 'Integrations' }), /Learn how to add links/);
  // collapsed to icons, the items keep their names
  await nav.getByRole('button', { name: 'Collapse the sidebar' }).click();
  await expect(nav.getByRole('button', { name: 'Expand the sidebar' })).toBeVisible();
  for (const name of ['Visualizations', 'Output files', 'Tuning analysis'])
    await expect(nav.getByRole('link', { name, exact: true })).toBeVisible();
  // the entries with pages: their icon shows them
  for (const name of ['Metrics', 'Integrations', 'Code'])
    await expect(nav.getByRole('button', { name, exact: true })).toBeVisible();
  expect(await nav.ariaSnapshot()).not.toMatch(/- (link|button):?\s*$/m);
  await expect_submenu_in_view(nav.getByRole('button', { name: 'Code', exact: true }), 'Repository');
  await page.waitForLoadState('networkidle');
});

// On narrow windows the sidebar is collapsed from the first paint, before the app runs (index.html): pages don't jump
test('the sidebar starts collapsed on narrow windows, before the app runs', async ({ page }) => {
  // the app's code doesn't run: only index.html's
  await page.route(/\.js(\?|$)/, route => route.fulfill({ contentType: 'text/javascript', body: '' }));
  for (const [width, page_leaves] of [[1000, '48px'], [1280, '']]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(`/${project}/commits`);
    const sider_width = await page.evaluate(() => document.documentElement.style.getPropertyValue('--qa-sider-width'));
    expect(sider_width, `${width}px`).toBe(page_leaves);
  }
});

// Phones: project pages fit the screen, their bars on one row; drawers and dialogs too
test('phones: project pages, their bars, drawers and dialogs fit the screen', async ({ page }, testInfo) => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  const with_runs = { ...commit, branch: 'feature/a-rather-long-branch-name', batches: { default: { id: 1, label: 'default', valid_outputs: 9, pending_outputs: 6, running_outputs: 0, failed_outputs: 3, aggregated_metrics: {}, outputs: {}, data: {} } } };
  await page.route(url => /^\/api\/v1\/(commit|commits)\/?$/.test(url.pathname), route => route.fulfill({ json: /commits/.test(route.request().url()) ? [with_runs] : with_runs }));
  const fits = async (what, width) => {
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `${what} at ${width}px`).toBeLessThanOrEqual(0);
  };
  for (const width of [390, 360]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(`/${project}/commits`);
    await expect(page.getByText('Hello world').first()).toBeVisible();
    await fits('commits list', width);
    // the bar's dates, refresh and search are all in view, the search an icon that takes the bar once focused
    const bar = page.locator('.bp6-navbar').first();
    expect(await bar.evaluate(element => element.scrollWidth - element.clientWidth), `commits bar at ${width}px`).toBeLessThanOrEqual(0);
    const search = page.getByPlaceholder(/Search, or go to/);
    await search.click();
    expect((await search.boundingBox()).width, `focused search at ${width}px`).toBeGreaterThan(width / 2);
    // focused, the search starts where the bar's content does and ends in the screen: nothing of the dates peeks out
    const search_box = await search.boundingBox();
    expect(search_box.x + search_box.width, `focused search at ${width}px`).toBeLessThanOrEqual(width);
    await expect(page.locator('.bp6-navbar .bp6-navbar-group').first()).toHaveCSS('visibility', 'hidden');
    await page.keyboard.press('Escape');

    await page.goto(`/${project}/commit/abc123`);
    await expect(page.getByRole('region', { name: 'What we compare' })).toBeVisible();
    await fits('commit page', width);
    // a row's filter takes the row once focused, without the help's tooltip, and stays in the screen
    const filter = page.getByRole('textbox', { name: 'Filter runs', exact: true });
    await filter.click();
    const filter_box = await filter.boundingBox();
    expect(filter_box.width, `focused filter at ${width}px`).toBeGreaterThan(width / 2);
    expect(filter_box.x + filter_box.width, `focused filter at ${width}px`).toBeLessThanOrEqual(width);
    await expect(page.getByRole('button', { name: 'How to filter runs' }).first()).toBeHidden();
    await fits('commit page, filter focused', width);
    await page.keyboard.press('Escape');
    await page.locator('body').click({ position: { x: 5, y: 400 } });
    // the header's rows end in the screen
    for (const row of await page.locator('.qa-comparison-header .qa-row').all()) {
      const box = await row.boundingBox();
      expect(box.x + box.width, `a header row at ${width}px`).toBeLessThanOrEqual(width + 1);
      for (const actions of await row.locator('.qa-row-actions').all()) {
        const end = await actions.boundingBox();
        expect(end.x + end.width, `a row's menus at ${width}px`).toBeLessThanOrEqual(width + 1);
      }
    }

    await page.goto(`/${project}/trends/master`);
    await expect(page.getByText('Performance over time').first()).toBeVisible();
    await fits('trends', width);

    await page.evaluate(() => { window.location.hash = '#whats-new'; });
    const drawer = page.locator('.bp6-drawer').filter({ hasText: "What's new" });
    // once it has slid in
    await expect(drawer).toHaveClass(/overlay-enter-done/);
    const box = await drawer.boundingBox();
    expect(box.x, `What's new at ${width}px`).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width, `What's new at ${width}px`).toBeLessThanOrEqual(width + 1);
  }
  await page.waitForLoadState('networkidle');
  // the release notes' older highlights name their icons in data: they load when the panel opens
  testInfo.errors_seen = testInfo.errors_seen.filter(error => !error.includes('blueprint-icons-loader'));
});

// Committers' avatars often can't be found or loaded
test('avatars that fail to load show initials', async ({ page }) => {
  await page.route('**/api/v1/commits**', route => route.fulfill({ json: [{ ...commit, committer_avatar_url: 'https://gitlab.example.com/alice.png' }] }));
  await page.goto(`/${project}/commits`);
  const avatar = page.getByRole('link', { name: 'Alice', exact: true }).getByRole('img');
  await expect(avatar).toHaveAttribute('src', /^data:image\/svg\+xml,/);
  await expect(avatar).toHaveAttribute('title', 'Alice');
  await page.waitForLoadState('networkidle');
});

// Users can list commits one line each: the choice is remembered
test('compact commit list', async ({ page }) => {
  await page.goto(`/${project}/commits`);
  const row = page.getByRole('listitem').filter({ hasText: 'Hello world' });
  await expect(row).toBeVisible();
  const comfortable_height = (await row.boundingBox()).height;
  await page.getByRole('radio', { name: 'Compact' }).click();
  await expect(page.getByRole('radio', { name: 'Compact' })).toHaveAttribute('aria-checked', 'true');
  await expect(row.getByRole('link', { name: 'Alice', exact: true })).toHaveAttribute('href', `/${project}/committer/Alice`);
  // one line, the whole message on hover
  expect((await row.boundingBox()).height).toBeLessThan(Math.min(comfortable_height, 45));
  await expect(row.getByText('Hello world')).toHaveAttribute('title', 'Hello world');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'Compact' })).toHaveAttribute('aria-checked', 'true');
  await expect(row).toBeVisible();
  // the commit's branch, from its row
  await row.getByRole('link', { name: 'master' }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/commits/master`));
  await expect(page.getByText('Hello world').first()).toBeVisible();
  await page.waitForLoadState('networkidle');
});

// A commit with all the results' tags at once: they wrap in their column, and never cover the date
test('compact commit rows with many results tags', async ({ page }) => {
  const batch = (label, counts) => ({ label, valid_outputs: 0, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, aggregated_metrics: {}, ...counts });
  const busy = { ...commit, branch: 'feature/a-rather-long-branch-name', committer_name: 'Alice Longname-Smith', batches: {
    default: batch('default', { valid_outputs: 120, pending_outputs: 30, running_outputs: 12, failed_outputs: 7 }),
    nightly: batch('nightly', { valid_outputs: 4 }),
    tuning: batch('tuning', { valid_outputs: 2 }),
  } };
  // the "What's new" dialog would cover the page
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/v1/commits**', route => route.fulfill({ json: [busy] }));
  for (const width of [1400, 1250, 1150, 1100, 1050, 950, 800, 700]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(`/${project}/commits`);
    await page.getByRole('radio', { name: 'Compact' }).click();
    const row = page.getByRole('listitem').filter({ hasText: 'Hello world' });
    await expect(row.getByText('7 failed', { exact: true })).toBeVisible();
    const date = row.locator('.compact-date');
    const right_of_date = (await date.isVisible()) ? (await date.boundingBox()).x + (await date.boundingBox()).width : 0;
    for (const text of ['18 pending', '12 running', '7 failed', '+2 batches', '120 runs']) {
      const box = await row.getByText(text, { exact: true }).boundingBox();
      expect(box.x, `"${text}" at ${width}px`).toBeGreaterThanOrEqual(right_of_date);
    }
  }
  await page.waitForLoadState('networkidle');
});

// The app's own pages, not projects: settings, admin, approving a CLI sign-in
const token = {
  id: 1, name: 'ci-bot', kind: 'personal', prefix: 'qab_pat_Xk3f', scopes: ['read', 'ingest'], projects: [],
  created_at: '2026-09-01T10:00:00Z', expires_at: '2036-09-01T10:00:00Z', last_used_at: null, status: 'active', data: {},
};
const user_management_api = {
  '/api/v1/user/me/': { ...api['/api/v1/user/me/'], is_admin: true, status: 'active' },
  '/api/v1/user/tokens': { tokens: [token] },
  '/api/v1/user/audit': { events: [], next_before_id: null },
  '/api/v1/user/preferences': { preferences: {}, updated_at: null },
  '/api/v1/admin/overview': { counts: { users: 3, active_30d: 2, admins: 1, pending: 0, disabled: 0, active_tokens: 1 }, checklist: [
    { id: 'ingest_auth', ok: false, severity: 'warning', title: 'Anyone can save runs', detail: 'Move ingest.auth to "warn", then "token".' },
  ] },
  '/api/v1/admin/users': { users: [{ id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', status: 'active', is_admin: true, login_type: 'LOCAL', active_tokens: 1 }], total: 1 },
  '/api/v1/auth/device': { client_name: 'qa CLI on host-12', hostname: 'host-12', scopes: ['read', 'ingest', 'act'], status: 'pending' },
  '/api/v1/project/access': {
    project, my_role: 'owner', via: 'grant', can_manage: true,
    visibility: { own: null, effective: 'internal', inherited_from: 'group', default: 'public' },
    owners: [{ type: 'user', id: 1, name: 'alice' }],
    grants: [
      { id: 1, subject: { type: 'user', id: 1, name: 'alice', full_name: 'Alice' }, role: 'owner', resource_id: project, inherited: false, source: 'manual', expires_at: null, granted_by: null, granted_at: '2026-09-01T10:00:00Z' },
      { id: 2, subject: { type: 'group', id: 7, name: 'camera-team' }, role: 'developer', resource_id: 'group', inherited: true, source: 'manual', expires_at: '2027-01-31T23:59:59Z', granted_by: { user_name: 'root' }, granted_at: '2026-09-01T10:00:00Z' },
    ],
    requests: [{ id: 3, user: { id: 2, user_name: 'bob', full_name: 'Bob' }, role: 'developer', message: 'I run the benchmarks.', status: 'pending', created_at: '2026-09-01T10:00:00Z' }],
  },
  '/api/v1/project/settings': {
    project, can_manage: true,
    gate: { rules: [{ metric: 'latency_p99', max_regression: '10%' }], max_failed_runs: 0, require_bit_accuracy: false, on_looser_rules: 'warn' },
    gate_updated: { at: '2026-09-01T10:00:00Z', by: 'alice' },
    reference: {
      exists: true, branch: 'master', has_config: true, has_gate: true, error: null, reference: 'master', batches: ['default'],
      rules: [{ metric: 'psnr', kind: 'max_regression', limit: 0.01, unit: '%', aggregate: 'median' }],
      max_failed_runs: 0, require_bit_accuracy: false,
    },
  },
  '/api/v1/project/metrics': {
    project, branch: 'master', total: 2,
    batch: { label: 'default', commit: 'a'.repeat(40), message: 'Faster decoder', branch: 'master', authored_datetime: '2026-09-01T10:00:00', is_reference: true, runs: 12, more_runs: false },
    metrics: [
      { metric: 'psnr', kind: 'number', runs: 12, aggregation: 'median', value: 31.2, definition: { label: 'PSNR', suffix: ' dB', smaller_is_better: false } },
      { metric: 'latency_p99', kind: 'number', runs: 12, aggregation: 'median', value: 8, definition: null },
    ],
    default_key: { source: 'automatic', metrics: ['psnr'] },
  },
  '/api/v1/directory': { users: [{ id: 2, user_name: 'bob', full_name: 'Bob' }], groups: [{ id: 7, name: 'camera-team' }] },
  '/api/v1/admin/groups': { groups: [{ id: 7, name: 'camera-team', description: 'Camera algorithms', member_count: 4, rule_count: 1 }] },
  '/api/v1/admin/grants': { grants: [{ id: 4, subject: { type: 'group', id: 8, name: 'qa' }, role: 'viewer', granted_at: '2026-09-01T10:00:00Z' }] },
};

test.describe('user management pages', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
    await page.route('**/api/**', route => {
      const { pathname } = new URL(route.request().url());
      const all = { ...api, ...user_management_api };
      const key = Object.keys(all).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
      return route.fulfill({ json: key ? all[key] : {} });
    });
  });

  test('settings: access tokens', async ({ page }) => {
    await page.goto('/settings/tokens');
    await expect(page.getByRole('tab', { name: 'Access tokens' })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByText('ci-bot')).toBeVisible();
    await page.getByRole('button', { name: 'New token' }).click();
    await expect(page.getByRole('dialog').getByText('What it can do')).toBeVisible();
    await page.waitForLoadState('networkidle');
  });

  test('admin: users', async ({ page }) => {
    await page.goto('/admin');
    await expect(page.getByText('Anyone can save runs')).toBeVisible();
    await page.getByRole('navigation', { name: 'Admin' }).getByRole('link', { name: 'Users' }).click();
    await expect(page).toHaveURL(/\/admin\/users$/);
    await expect(page.getByRole('navigation', { name: 'Admin' }).getByRole('link', { name: 'Users' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('link', { name: 'Alice' })).toBeVisible();
    await page.waitForLoadState('networkidle');
  });

  test('project access', async ({ page }) => {
    await page.goto(`/${project}/access`);
    await expect(page.getByRole('table', { name: 'Members' }).getByText('camera-team')).toBeVisible();
    // Access is one of the project's Admin pages: the sidebar highlights Admin, the page's tabs say which one
    await expect(page.getByRole('navigation', { name: 'Navigation' }).getByRole('link', { name: /^Admin/ })).toHaveClass(/active/);
    await expect(page.getByRole('navigation', { name: 'Project admin' }).getByRole('link', { name: 'Access' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByText('I run the benchmarks.')).toBeVisible();
    await page.getByRole('button', { name: 'Add member' }).click();
    await page.getByRole('dialog').getByLabel('User or group').fill('bo');
    await expect(page.getByRole('option', { name: /Bob/ })).toBeVisible();
    await page.waitForLoadState('networkidle');
  });

  test('project quality gate', async ({ page }) => {
    await page.goto(`/${project}/access`);
    // from the sidebar's Admin pages
    const nav = page.getByRole('navigation', { name: 'Navigation' });
    await nav.getByRole('button', { name: 'Admin pages' }).click();
    await nav.getByRole('link', { name: 'Quality' }).click();
    await expect(page).toHaveURL(new RegExp(`/${project}/admin/gate$`));
    await expect(page.getByRole('navigation', { name: 'Project admin' }).getByRole('link', { name: 'Quality' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('table', { name: 'Rules in qaboard.yaml' }).getByText('median may get worse by at most')).toBeVisible();
    // what the project measures, the metrics owners star come first
    const metrics = page.getByRole('table', { name: 'Metrics' });
    await expect(metrics.getByRole('row', { name: /PSNR/ })).toContainText('31.2 dB');
    await metrics.getByRole('button', { name: 'Key metric: latency_p99' }).click();
    await expect(metrics.getByRole('row').nth(1)).toContainText('latency_p99');
    await expect(page.getByRole('button', { name: 'Save the metrics' })).toBeEnabled();
    // owners edit the project rules
    const rule = page.getByRole('group', { name: 'Rule 1' });
    await expect(rule.getByLabel('Metric')).toHaveValue('latency_p99');
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await rule.getByLabel('Limit').fill('20%');
    await expect(rule.getByText(/^Fails when .*latency_p99 is more than 20% worse/)).toBeVisible();
    // their options are folded, and only those that make sense for the limit
    await rule.getByRole('button', { name: 'Options' }).click();
    await expect(rule.getByLabel('Compare with')).toBeVisible();
    await expect(rule.getByLabel('Tests that may be over')).toHaveCount(0);
    await rule.getByLabel('Only the platforms').fill('jetson-*');
    await expect(rule.getByText(/Only for the platform jetson-\*\.$/)).toBeVisible();
    // the metrics runs return are suggested, for each name of the list
    await rule.getByLabel('Metric').press('End');
    await rule.getByLabel('Metric').pressSequentially(', ps');
    await rule.getByRole('option', { name: /^psnr/ }).click();
    await expect(rule.getByLabel('Metric')).toHaveValue('latency_p99, psnr');
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
    await page.waitForLoadState('networkidle');
  });

  test('admin: groups and roles on all projects', async ({ page }) => {
    await page.goto('/admin/groups');
    await expect(page.getByRole('link', { name: 'camera-team' })).toBeVisible();
    await page.getByRole('navigation', { name: 'Admin' }).getByRole('link', { name: 'Overview' }).click();
    await page.getByRole('tab', { name: /Roles on all projects/ }).click();
    await expect(page).toHaveURL(/\/admin\/overview\/roles$/);
    await expect(page.getByRole('table', { name: 'Roles on all projects' }).getByText('qa')).toBeVisible();
    await page.waitForLoadState('networkidle');
  });

  test('narrow screens: no sideways scrolling', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    for (const path of ['/settings/tokens', '/admin/users', '/admin/groups', '/admin', '/', `/${project}/access`, `/${project}/admin/gate`]) {
      await page.goto(path);
      await page.waitForLoadState('networkidle');
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
  });

  test('device sign-in approval', async ({ page }) => {
    await page.goto('/device?code=WDJB-MJHT');
    await expect(page.getByText('Authorize qa CLI on host-12?')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Approve' })).toBeVisible();
    await page.waitForLoadState('networkidle');
  });

  test('signed out: pages that need a user go to the sign-in page, single sign-on first', async ({ page }) => {
    await page.route('**/api/v1/user/me/', route => route.fulfill({ json: { is_authenticated: false } }));
    await page.route('**/api/v1/auth/providers**', route => route.fulfill({ json: {
      providers: [
        { id: 'sso', type: 'oidc', kind: 'redirect', name: 'Company SSO', recommended: true, start_url: '/api/v1/auth/oidc/sso/start?next=%2Fsettings' },
        { id: 'local', type: 'local', kind: 'password', name: 'QA-Board account', recommended: false, start_url: null },
      ],
      password_form: true, local_signup: false, auto_redirect: false, password_reset: 'email', min_password_length: 8,
    } }));
    await page.goto('/settings');
    await expect(page).toHaveURL(/\/login\?next=%2Fsettings$/);
    await expect(page.getByRole('button', { name: 'Company SSO' })).toHaveAttribute('href', '/api/v1/auth/oidc/sso/start?next=%2Fsettings');
    const form = page.getByRole('form', { name: 'Sign in with a user name and password' });
    await expect(form.getByRole('textbox', { name: 'User name' })).toBeVisible();
    await expect(form.getByLabel('Password', { exact: true })).toBeVisible();
    await expect(form.getByRole('button', { name: 'Sign in' })).toBeVisible();
    // local accounts that forgot their password get a link by email
    await page.getByRole('button', { name: 'Forgot your password?' }).click();
    await expect(page.getByRole('form', { name: 'Reset your password' }).getByLabel('User name or email')).toBeVisible();
  });
});
