// The run pane: a run's outputs next to the metrics tables, stepping through the rows (src/components/runPane/)
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const qatools_config = {
  outputs: { visualizations: [{ name: 'Report', path: 'report.txt' }], main_metrics: ['psnr'] },
};
const metrics = { available_metrics: { psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false } }, main_metrics: ['psnr'], default_metric: 'psnr' };

const letters = 'abcdefghijklmnopqrstuvwxyz234567';
const public_id = n => `runrunrunrun${letters[Math.floor(n / 32 / 32)]}${letters[Math.floor(n / 32) % 32]}${letters[n % 32]}z`;
const output = (id, psnr) => ({
  id, public_id: public_id(id), platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: { psnr }, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z', output_dir_url: `/s/mnt/qaboard/${id}/output`,
  test_input_database: '/mnt/captures', test_input_path: `scene-${String(id % 100).padStart(2, '0')}.raw`, test_input_metadata: {},
});
const commit = (id, message, outputs) => ({
  id, hexsha: id, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config, qatools_metrics: metrics },
  batches: { default: {
    id: outputs[0].id, label: 'default', data: {}, valid_outputs: outputs.length, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: Object.fromEntries(outputs.map(o => [o.id, o])),
  } },
});
// 60 runs, the best first; one of three changed
const nb_runs = 60;
const changes = i => i % 3 === 0;
const commits = {
  aaaa: commit('aaaa', 'Denoiser', Array.from({ length: nb_runs }, (_, i) => output(100 + i, 90 - i - (changes(i) ? 5 : 0)))),
  bbbb: commit('bbbb', 'Before', Array.from({ length: nb_runs }, (_, i) => output(200 + i, 90 - i))),
};

test.beforeEach(async ({ page }, testInfo) => {
  testInfo.errors_seen = [];
  page.on('console', msg => msg.type() === 'error' && testInfo.errors_seen.push(msg.text()));
  page.on('pageerror', error => testInfo.errors_seen.push(error.message));
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config, qatools_metrics: metrics }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
    '/api/v1/project': { qatools_config, qatools_metrics: metrics },
    '/api/v1/project/branches': ['master'],
    '/api/v1/milestones': { milestones: [], favorite_groups: [] },
  };
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const id = pathname.match(/^\/api\/v1\/commit\/([a-z]+)$/)?.[1];
    if (id) return route.fulfill({ json: commits[id] });
    const key = Object.keys(api).sort((x, y) => y.length - x.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const id = pathname.match(/qaboard\/(\d+)\//)?.[1];
    if (pathname.endsWith('/manifest.outputs.json')) return route.fulfill({ json: { 'report.txt': { st_size: 20, md5: id } } });
    if (pathname.endsWith('/report.txt')) return route.fulfill({ body: `report of run ${id}\n`, contentType: 'text/plain' });
    return route.fulfill({ status: 404 });
  });
});

// Monaco's, when a file is replaced while it compares it: stepping through the runs faster than it compares
const diff_replaced = /no diff result available/;
// oxlint-disable-next-line no-empty-pattern
test.afterEach(async ({}, testInfo) => {
  expect(testInfo.errors_seen.filter(e => !e.includes('404') && !diff_replaced.test(e)), 'errors in the browser console').toEqual([]);
});

const diff = `/${project}/commit/aaaa?reference=bbbb&selected_views=metrics-diff`;
const pane = page => page.getByRole('complementary', { name: 'Run outputs' });
const row = (page, n) => page.locator(`tr[data-run="${public_id(100 + n)}"]`);
const shows = async (page, name, position) => {
  await expect(pane(page).getByRole('heading', { name })).toBeVisible();
  await expect(pane(page).getByText(position, { exact: true })).toBeVisible();
};
const order = page => page.locator('tr[data-run]').evaluateAll(rows => rows.map(row => row.dataset.run));

test('opens from a row, steps through the table, closes', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto(diff);
  const runs = await expect.poll(() => order(page).then(ids => ids.length)).toBe(nb_runs).then(() => order(page));
  const cell = page.locator('tr[data-run]').nth(4).locator('td').first();
  const before = await cell.boundingBox();
  await cell.click();
  await expect(pane(page).getByText('5 of 60', { exact: true })).toBeVisible();
  // the row stays where it was, next to the pane
  const after = await cell.boundingBox();
  expect(Math.abs(after.y - before.y)).toBeLessThan(2);
  expect((await page.locator('table').first().locator('xpath=..').boundingBox()).x).toBeLessThan((await pane(page).boundingBox()).x);
  await expect(page).toHaveURL(new RegExp(`run=${runs[4]}`));

  // to the last run: its row is in view
  for (let i = 5; i < nb_runs; i++) await page.keyboard.press('ArrowDown');
  await expect(pane(page).getByText('60 of 60', { exact: true })).toBeVisible();
  await expect(page.locator('tr[aria-current]')).toHaveAttribute('data-run', runs.at(-1));
  await expect(page.locator('tr[aria-current]')).toBeInViewport({ ratio: 1 });
  await expect(pane(page).getByRole('button', { name: 'Next run' })).toBeDisabled();
  const last = 100 + (await page.locator('tr[aria-current]').innerText()).match(/scene-(\d+)/)[1] * 1;
  await expect(pane(page).getByText(`report of run ${last}`)).toBeVisible();
  // back up, below the table's header
  for (let i = 0; i < 40; i++) await page.keyboard.press('ArrowUp');
  await expect(pane(page).getByText('20 of 60', { exact: true })).toBeVisible();
  const header = await page.locator('thead tr.stick').last().boundingBox();
  await expect.poll(async () => (await page.locator('tr[aria-current]').boundingBox()).y).toBeGreaterThanOrEqual(header.y + header.height);

  await page.keyboard.press('Escape');
  await expect(pane(page)).toHaveCount(0);
  await expect(page).not.toHaveURL(/run=/);
  await expect(page.locator(`tr[data-run="${runs[19]}"] [data-open-run]`)).toBeFocused();
});

test('only the runs that changed, and a link to a run', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto(`${diff}&run=${public_id(103)}`);
  await shows(page, /scene-03\.raw/, /^\d+ of 60$/);
  await expect(pane(page).locator('.run-pane-reason')).toHaveText(/^Regressed · PSNR -5 dB/);
  // its card shows, and doesn't say it again
  await expect(pane(page).getByText('report of run 103')).toBeVisible();
  await expect(pane(page).getByTestId('run-reason')).toHaveCount(0);
  await page.locator('label', { hasText: 'Only runs that changed' }).click();
  await expect(pane(page).getByText(/^\d+ of 20$/)).toBeVisible();
  const changed = await order(page);
  expect(changed).toHaveLength(20);
  const next = changed[changed.indexOf(public_id(103)) + 1];
  await pane(page).getByRole('button', { name: 'Next run' }).click();
  const current = page.locator('tr[aria-current]');
  await expect(current).toHaveAttribute('data-run', next);
  // typing isn't stepping
  await page.getByPlaceholder(/Filter runs/).first().focus();
  await page.keyboard.press('ArrowDown');
  await expect(current).toHaveAttribute('data-run', next);

  await pane(page).getByRole('link', { name: 'Show it in Visualizations' }).click();
  await expect(page).toHaveURL(/selected_views=visualizations/);
  await expect(pane(page)).toHaveCount(0);
  const id = Object.values(commits.aaaa.batches.default.outputs).find(output => output.public_id === next).id;
  await expect(page.locator(`[data-output-id="${id}"]`)).toBeInViewport();
  // also when its section starts folded: nothing changed in it
  await page.goto(`${diff.replace('metrics-diff', 'visualizations')}&run=${public_id(101)}`);
  await expect(page.locator('[data-output-id="101"]')).toBeInViewport();
  await expect(page.getByRole('button', { name: /^Same metrics/ })).toHaveAttribute('aria-expanded', 'true');
  // unknown runs are ignored
  await page.goto(`${diff}&run=${'z'.repeat(16)}`);
  await expect(page.locator('tr[data-run]').first()).toBeVisible();
  await expect(pane(page)).toHaveCount(0);
});

test('the view options and the pane share the room', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => localStorage.setItem('controls-panel-expanded', 'true'));
  await page.goto(diff);
  const options = page.getByRole('complementary', { name: 'View options' });
  const width = async () => (await options.boundingBox()).width;
  await expect.poll(width).toBeGreaterThan(200);
  await row(page, 0).locator('td').first().click();
  await expect(pane(page)).toBeVisible();
  await expect.poll(width).toBeLessThan(100);
  // opening one closes the other
  await page.keyboard.press('o');
  await expect(pane(page)).toHaveCount(0);
  await expect.poll(width).toBeGreaterThan(200);
});

test('on phones, it takes the whole screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(diff);
  await row(page, 0).locator('td').first().click();
  await expect(pane(page)).toBeVisible();
  await expect.poll(async () => {
    const { x, y, width, height } = await pane(page).boundingBox();
    return [x, y, width, height].map(Math.round);
  }).toEqual([0, 0, 390, 844]);
  // the menus show over it: a trial click fails when something covers the item
  await pane(page).getByRole('button', { name: 'Run actions' }).first().click();
  await page.getByRole('menuitem').first().click({ trial: true });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menuitem')).toHaveCount(0);
  await pane(page).getByRole('button', { name: "Close the run's outputs" }).click();
  await expect(pane(page)).toHaveCount(0);
});
