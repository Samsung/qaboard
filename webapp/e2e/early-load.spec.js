// The files the pages start from (chunks.js), and what index.html asks for before the app runs (earlyLoad.js)
import { expect, test } from './fixtures/test';

const visit = async (page, url) => {
  const requests = [], warnings = [];
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  page.on('console', message => { if (/preload/i.test(message.text())) warnings.push(message.text()); });
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.goto(url);
  return { requests, warnings };
};

test('what index.html asks for early is what the page uses, downloaded once', async ({ page }) => {
  const commit = id => ({ id, hexsha: id, branch: 'main', message: `Commit ${id}`, data: {}, authored_datetime: '2026-09-01T10:00:00Z', parents: [], batches: {} });
  await page.route('**/api/**', route => {
    const id = /\/api\/v1\/commit\/([0-9a-f]+)/.exec(route.request().url())?.[1];
    return route.fulfill({ json: id ? commit(id) : {} });
  });
  const { requests, warnings } = await visit(page, '/group/repo/commit/0a1b?reference=0c2d');
  await expect(page.getByText('Commit 0a1b').first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  const times = pathname => requests.filter(asked => asked === pathname).length;
  expect(times('/api/v1/commit/0a1b')).toBe(1);
  expect(times('/api/v1/commit/0c2d')).toBe(1);
  expect(times('/api/v1/project')).toBe(1);
  expect(times('/api/v1/config')).toBe(1);
  const assets = requests.filter(asked => asked.startsWith('/assets/'));
  expect(assets.filter((asset, index) => assets.indexOf(asset) !== index)).toEqual([]);
  // "A preload for ... is found, but is not used because the request credentials mode does not match"
  expect(warnings).toEqual([]);
});

test('the default reference is asked early too, once', async ({ page }) => {
  const commit = id => ({ id, hexsha: id, branch: 'main', message: `Commit ${id}`, data: {}, authored_datetime: '2026-09-01T10:00:00Z', parents: [], batches: {} });
  await page.route('**/api/**', route => {
    const id = /\/api\/v1\/commit\/([0-9a-f]*)\?/.exec(route.request().url())?.[1];
    return route.fulfill({ json: id === undefined ? {} : commit(id || '0c2d') });
  });
  const asked = [];
  page.on('request', request => asked.push(request.url().replace(/^https?:\/\/[^/]+/, '')));
  const { warnings } = await visit(page, '/group/repo/commit/0a1b');
  await expect(page.getByText('Commit 0a1b').first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  // with their outputs: the page also asks for summaries of other commits
  expect(asked.filter(url => url.startsWith('/api/v1/commit/') && !url.includes('with_outputs=false')))
    .toEqual(['/api/v1/commit/0a1b?project=group%2Frepo', '/api/v1/commit/?project=group%2Frepo']);
  expect(warnings).toEqual([]);
});

test('lists of commits: what they wait for is asked early, once', async ({ page, browserName }) => {
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const json = pathname === '/api/v1/user/me/' ? { is_authenticated: true, is_logged: true, user_id: 1, user_name: 'alice' } : /batches|commits/.test(pathname) ? [] : {};
    return route.fulfill({ json });
  });
  const asked = [];
  page.on('request', request => asked.push(request.url().replace(/^https?:\/\/[^/]+/, '')));
  const { warnings } = await visit(page, '/group/repo');
  await page.waitForLoadState('networkidle');
  const early = await page.evaluate(() => performance.getEntriesByType('resource')
    .filter(({ initiatorType, name }) => initiatorType === 'link' && name.includes('/api/')).map(({ name }) => name.slice(window.location.origin.length)));
  // not in Safari, which would ask for them again (earlyLoad.js)
  expect(early).toHaveLength(browserName === 'webkit' ? 0 : 5);
  // the app used them: it didn't ask again
  const waited_for = asked.filter(url => /^\/api\/v1\/(config|project\?|user\/me|batches\?.*scope=mine.*limit=1&)/.test(url));
  expect(waited_for).toHaveLength(5);
  expect(new Set(waited_for).size).toBe(5);
  expect(asked.some(url => url.startsWith('/api/v1/commits/'))).toBe(true);
  expect(warnings).toEqual([]);
});

test('the file browser shows a folder, without the web app', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ json: {} }));
  const { requests } = await visit(page, '/s/outputs/run/');
  await expect(page.getByRole('link', { name: 'outputs' })).toBeVisible();
  await expect(page).toHaveTitle('run · QA-Board');
  expect(requests.filter(asked => asked.startsWith('/assets/main-'))).toEqual([]);
});
