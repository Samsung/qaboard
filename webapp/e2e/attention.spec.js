// What needs a look first: the runs' sections on the commit page, how people fold them, sort and group the runs.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const run = (id, input, metrics, rest) => ({
  id, test_input_path: input, test_input_database: '/', configurations: [], platform: 'linux', output_type: 'run', metrics,
  test_input_metadata: { scene: input.split('/')[0] }, is_failed: false, is_pending: false, data: {}, output_dir_url: `/s/${id}`, ...rest,
});
const commit = (id, runs) => ({
  id, hexsha: id, project_id: project, branch: 'master', committer_name: 'Alice', message: id, parents: [], data: {},
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z', latest_output_datetime: '2026-09-01T10:00:00Z',
  batches: { default: { id: `${id}1`, label: 'default', data: {}, outputs: Object.fromEntries(runs.map(r => [r.id, r])) } },
});
const commits = {
  abc123: commit('abc123', [
    run(1, 'day/same.png', { psnr: 40 }), run(2, 'day/better.png', { psnr: 42 }), run(3, 'night/worse.png', { psnr: 36 }),
    run(4, 'night/worst.png', { psnr: 30 }), run(5, 'day/crash.png', {}, { is_failed: true }), run(6, 'day/small.png', { psnr: 40.02 }),
  ]),
  def456: commit('def456', ['day/same.png', 'day/better.png', 'night/worse.png', 'night/worst.png', 'day/crash.png', 'day/small.png']
    .map((input, index) => run(11 + index, input, { psnr: 40 }))),
};
const data = {
  qatools_config: { outputs: { visualizations: [{ name: 'Report', path: 'report.txt' }] } },
  qatools_metrics: { summary_metrics: ['psnr'], main_metrics: ['psnr'], available_metrics: { psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false } } },
};

test.beforeEach(async ({ page }) => {
  await page.route('**/s/**', route => route.request().url().includes('manifest') ? route.fulfill({ json: { 'report.txt': { md5: 'a', st_size: 2 } } }) : route.fulfill({ body: 'ok' }));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const id = pathname.match(/\/commit\/(\w+)/)?.[1];
    if (id) return route.fulfill({ json: commits[id] ?? {} });
    if (pathname.startsWith('/api/v1/user/me')) return route.fulfill({ json: { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', login_type: 'local' } });
    if (pathname.startsWith('/api/v1/projects')) return route.fulfill({ json: { [project]: { id: project, data } } });
    if (pathname === '/api/v1/project') return route.fulfill({ json: data });
    if (/branches|commits|batches/.test(pathname)) return route.fulfill({ json: [] });
    return route.fulfill({ json: {} });
  });
});

const url = `/${project}/commit/abc123?reference=def456&selected_views=visualizations`;
const sections = page => page.locator('.qa-runs-section-label').allTextContents();
const runs = page => page.locator('.output-card[data-output-id]').evaluateAll(cards => cards.map(card => card.dataset.outputId));

test('failed and regressed runs come first and say why; the others are folded, until people unfold them', async ({ page }) => {
  await page.goto(url);
  await expect.poll(() => sections(page)).toEqual(['Failed', 'Regressed', 'Improved', 'Small changes', 'Same metrics']);
  expect(await runs(page)).toEqual(['5', '4', '3', '2']);
  // the section and the metric's tag say it all
  await expect(page.locator('.output-card[data-output-id="4"]')).toContainText('30 dB-25%');
  await page.getByRole('button', { name: /Same metrics/ }).click();
  await expect.poll(() => runs(page)).toEqual(['5', '4', '3', '2', '1']);
  await expect(page.getByTestId('run-reason')).toHaveCount(0);
  // remembered
  await page.reload();
  await expect.poll(() => runs(page)).toEqual(['5', '4', '3', '2', '1']);
});

test('runs that miss their targets come after the failed ones, in amber, with the reason', async ({ page }) => {
  const missing = { ...commits.abc123 };
  const outputs = structuredClone(missing.batches.default.outputs);
  outputs[4].missed = [{ metric: 'psnr', value: 30, target: 32, smaller_is_better: false }];
  outputs[1].missed = [{ reason: 'no face found' }];
  await page.route('**/api/v1/commit/abc123**', route => route.fulfill({ json: { ...missing, batches: { default: { ...missing.batches.default, outputs } } } }));
  await page.goto(url);
  await expect.poll(() => sections(page)).toEqual(['Failed', 'Miss their targets', 'Regressed', 'Improved', 'Small changes']);
  expect(await runs(page)).toEqual(['5', '4', '1', '3', '2']);
  await expect(page.locator('[data-output-id="4"]').getByTestId('run-reason')).toHaveText('Misses its targets: PSNR 30 dB, target ≥ 32 dB');
  await expect(page.locator('[data-output-id="1"]').getByTestId('run-reason')).toHaveText('Misses its targets: no face found');
  // the header doesn't say that all is well
  await expect(page.getByText('2 missed')).toBeVisible();
  await page.goto(`${url}&filter=status%3Amissed`);
  await expect.poll(() => runs(page)).toEqual(['4', '1']);
});

test('runs sort by a metric, the worst first, and group by the metadata of their inputs', async ({ page }) => {
  await page.goto(url);
  await page.getByRole('combobox', { name: 'Sort runs by' }).selectOption('psnr');
  await expect.poll(() => runs(page)).toEqual(['4', '3', '1', '6', '2', '5']);
  await expect(page).toHaveURL(/sort_by=psnr/);
  await page.getByRole('combobox', { name: 'Group runs by' }).selectOption('meta.scene');
  await expect.poll(() => sections(page)).toEqual(['night', 'day']);
  // the header stays in view while the section's runs scroll
  await page.locator('[data-output-id="2"]').scrollIntoViewIfNeeded();
  await expect(page.getByRole('button', { name: /^day/ })).toBeInViewport();
});

test('j and k go from run to run, from where people are, and links open the page there', async ({ page }) => {
  await page.goto(url);
  const current = page.locator('.output-card[aria-current]');
  await expect.poll(() => runs(page)).toEqual(['5', '4', '3', '2']);
  await page.keyboard.press('j');
  await expect(current).toHaveAttribute('data-output-id', '5');
  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expect(current).toHaveAttribute('data-output-id', '3');
  await expect(page.getByTestId('run-position')).toHaveText('2 of 2');
  // folded runs are skipped
  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expect(current).toHaveAttribute('data-output-id', '2');
  await page.keyboard.press('k');
  await expect(current).toHaveAttribute('data-output-id', '3');
  await expect(page).toHaveURL(/[?&]run=3/);
  // the letters typed in the filter are letters: they filter the runs, and people stay on the same one
  const filter = page.getByRole('textbox', { name: 'Filter runs', exact: true });
  await filter.press('j');
  await expect(page.getByRole('heading', { name: 'No run matches “j”' })).toBeVisible();
  await filter.press('Backspace');
  await expect(current).toHaveAttribute('data-output-id', '3');

  // a link to a run of a folded section
  await page.goto(`${url}&run=1`);
  await expect(current).toHaveAttribute('data-output-id', '1');
  await expect(current).toBeInViewport();
});

test('Shift+j goes to the next section, Enter unfolds it, and j goes to its first run', async ({ page }) => {
  await page.goto(url);
  await expect.poll(() => runs(page)).toEqual(['5', '4', '3', '2']);
  await page.getByRole('button', { name: /^Improved/ }).focus();
  await page.keyboard.press('Shift+J');
  await expect(page.getByRole('button', { name: /^Small changes/ })).toBeFocused();
  await page.keyboard.press('Shift+J');
  await expect(page.getByRole('button', { name: /^Same metrics/ })).toBeFocused();
  await page.keyboard.press('Enter');
  await page.keyboard.press('j');
  await expect(page.locator('.output-card[aria-current]')).toHaveAttribute('data-output-id', '1');
});

test('in the metrics tables, j moves the focus from row to row, then steps through the runs opened', async ({ page }) => {
  await page.goto(url.replace('visualizations', 'metrics-diff'));
  await expect(page.locator('tr[data-run]').first()).toBeVisible();
  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expect(page.locator('tr[data-run="4"] [data-open-run]')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('complementary', { name: 'Run outputs' })).toContainText('2 of 6');
  await page.keyboard.press('j');
  await expect(page.getByRole('complementary', { name: 'Run outputs' })).toContainText('3 of 6');
});
