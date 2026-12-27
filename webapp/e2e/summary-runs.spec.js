// The Metrics' Summary compares the runs matched with the new ones, and counts all the reference's runs if people ask. The
// page's link keeps it. Against a mocked API.
import { test, expect } from '@playwright/test';

const project = 'group/repo';
const qatools_metrics = { available_metrics: { psnr: { label: 'PSNR', smaller_is_better: false, suffix: 'dB', target: 30 } }, summary_metrics: ['psnr'] };
const output = (id, input, psnr, configuration = 'base', more = {}) => ({
  id, platform: 'linux', configurations: [configuration], extra_parameters: {}, metrics: { psnr }, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false, created_date: '2026-09-01T10:00:00Z', output_dir_url: `/s/mnt/qaboard/${id}/output`,
  test_input_database: '/mnt/database', test_input_path: `images/${input}.png`, test_input_metadata: {}, ...more,
});
const commit = (hexsha, branch, runs) => ({
  id: hexsha, hexsha, project_id: project, branch, committer_name: 'Alice', message: `On ${branch}`,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z', latest_output_datetime: '2026-09-01T10:00:00Z',
  parents: [], deleted: false, data: { qatools_config: {}, qatools_metrics },
  batches: { default: {
    id: runs[0].id, label: 'default', data: {}, valid_outputs: runs.length, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: Object.fromEntries(runs.map(run => [run.id, run])),
  } },
});
const [a, b, c, d, e] = ['a', 'b', 'c', 'd', 'e'].map(letter => letter.repeat(40));
const commits = {
  [a]: commit(a, 'feat/denoise', [output(1, 'day', 40), output(2, 'dusk', 36)]),
  // two inputs more than the new results
  [b]: commit(b, 'master', [output(11, 'day', 38), output(12, 'dusk', 34), output(13, 'night', 24), output(14, 'fog', 20)]),
  // a sweep on day, and an input that master doesn't have: each run is its reference's
  [d]: commit(d, 'sweep', [output(31, 'day', 38, 'x1'), output(32, 'day', 38, 'x2'), output(33, 'day', 38, 'x3'), output(34, 'fog', 20), output(35, 'rain', 90)]),
  // night crashed after it sent a first value
  [e]: commit(e, 'crash', [output(41, 'day', 40), output(42, 'dusk', 36), output(43, 'night', 2, 'base', { is_failed: true })]),
  [c]: commit(c, 'tuning', [output(21, 'day', 39), output(22, 'dusk', 35), output(23, 'night', 25)]),
};

test.beforeEach(async ({ page }) => {
  // references are called by their branch and date, with the year when it's another one
  await page.clock.setFixedTime(new Date('2026-12-26T12:00:00Z'));
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/s/**', route => route.fulfill({ status: 404 }));
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    const id = url.pathname.match(/^\/api\/v1\/commit\/(\w+)$/)?.[1];
    if (commits[id]) return route.fulfill({ json: commits[id] });
    const branch = url.searchParams.get('branch');
    const api = {
      '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
      '/api/v1/projects': { [project]: { data: { qatools_config: {}, qatools_metrics }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 3 } },
      '/api/v1/project': { qatools_config: {}, qatools_metrics },
      '/api/v1/project/branches': ['master'],
      '/api/v1/commits': Object.values(commits).filter(commit => !branch || commit.branch === branch),
    };
    const key = Object.keys(api).sort((x, y) => y.length - x.length).find(k => url.pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
});

const average_of = (page, name) => page.getByRole('table', { name: 'Summary of the metrics' }).getByRole('row').nth(1).getByRole('cell').nth(name === 'new' ? 0 : 2);

test('the Summary says which runs of the reference it leaves out, and counts them all if asked', async ({ page }) => {
  await page.setViewportSize({ width: 1300, height: 700 });
  await page.goto(`/${project}/commit/${a}?reference=${b}&selected_views=summary`);
  await expect(page.getByText('Leaves out 2 runs of master · Sep 1 without a match in new.')).toBeVisible();
  await expect(average_of(page, 'master')).toHaveText('36dB');
  await page.screenshot({ path: test.info().outputPath('matched.png') });

  await page.getByRole('radio', { name: 'All runs' }).click();
  await expect(average_of(page, 'master')).toHaveText('29dB');
  await page.screenshot({ path: test.info().outputPath('all.png') });
  await expect(page).toHaveURL(/summary_runs/);
  await page.reload();
  await expect(average_of(page, 'master')).toHaveText('29dB');
  await expect(page.getByText(/^Includes 2 runs of master · Sep 1/)).toBeVisible();

  // filtering the new runs doesn't bring back what it hides: dusk isn't "left out"
  await page.getByRole('textbox', { name: 'Filter runs', exact: true }).fill('day');
  await expect(average_of(page, 'new')).toHaveText('40dB');
  await expect(page.getByText(/^Includes 2 runs of master · Sep 1/)).toBeVisible();
  await page.waitForLoadState('networkidle');
});

test('a sweep is compared input by input, and people choose how to combine the runs', async ({ page }) => {
  await page.setViewportSize({ width: 1300, height: 700 });
  await page.goto(`/${project}/commit/${d}?reference=${b}&selected_views=summary`);
  const change = page.getByRole('table', { name: 'Summary of the metrics' }).getByRole('row').nth(1).getByRole('cell').nth(1);
  // (3 x 38 + 20) / 4 on both sides
  await expect(average_of(page, 'new')).toHaveText('33.5dB');
  await expect(average_of(page, 'master')).toHaveText('33.5dB');
  await expect(change).toHaveText('0%');
  await expect(page.getByText(/^Leaves out 2 runs of master · Sep 1 without a match in new and 1 run of new without a match in master · Sep 1\.$/)).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('sweep.png') });

  await page.getByRole('combobox', { name: 'How to combine the runs' }).selectOption({ label: 'Geometric mean' });
  await expect(page.getByRole('columnheader', { name: 'new geometric mean' })).toBeVisible();
  await expect(average_of(page, 'new')).toHaveText('32.4dB');
  await expect(page).toHaveURL(/summary_aggregation.*geomean/);
  await page.reload();
  await expect(average_of(page, 'master')).toHaveText('32.4dB');
  await page.screenshot({ path: test.info().outputPath('geomean.png') });
  await page.getByRole('combobox', { name: 'How to combine the runs' }).selectOption({ label: 'Average' });
  await expect(page).not.toHaveURL(/summary_aggregation/);
  await page.waitForLoadState('networkidle');
});

test('with several references, the Summary counts all their runs if asked', async ({ page }) => {
  await page.setViewportSize({ width: 1300, height: 700 });
  await page.goto(`/${project}/commit/${a}?reference=${b}&compare=${c}&selected_views=summary`);
  const row = name => page.getByRole('row').filter({ has: page.getByRole('rowheader', { name, exact: true }) });
  await expect(page.getByText('Leaves out runs (2 of master · Sep 1, 1 of tuning · Sep 1) without a match in new.')).toBeVisible();
  await expect(row('tuning · Sep 1').getByRole('cell').first()).toHaveText('2');
  await page.getByRole('radio', { name: 'All runs' }).click();
  await expect(row('tuning · Sep 1').getByRole('cell').first()).toHaveText('3');
  await expect(row('tuning · Sep 1')).toContainText('33dB');
  await page.screenshot({ path: test.info().outputPath('several.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: test.info().outputPath('phone.png') });
  await page.waitForLoadState('networkidle');
});

test('the Summary leaves failed runs out, and counts them if asked', async ({ page }) => {
  await page.setViewportSize({ width: 1300, height: 700 });
  await page.goto(`/${project}/commit/${e}?reference=${b}&selected_views=summary`);
  await expect(page.getByText('Leaves out a failed run (1 of new).')).toBeVisible();
  await expect(average_of(page, 'new')).toHaveText('38dB');
  // nor its reference's run
  await expect(average_of(page, 'master')).toHaveText('36dB');
  await page.getByText('Count failed runs').click();
  await expect(average_of(page, 'new')).toHaveText('26dB');
  await expect(average_of(page, 'master')).toHaveText('32dB');
  await expect(page).toHaveURL(/summary_failed/);
  await page.reload();
  await expect(average_of(page, 'new')).toHaveText('26dB');
  await page.getByText('Count failed runs').click();
  await expect(page).not.toHaveURL(/summary_failed/);
});
