// What runs log while they run (run.log() in Python): their series show on their card, without anything in
// qaboard.yaml, next to the reference run's. Against a mocked API and storage.
import { test, expect } from '@playwright/test';

const project = 'group/repo';
const qatools_config = {};

// a training's loss, and the reference's, a bit worse
const curve = (points, scale) => ({
  points,
  step: Array.from({ length: points }, (_, i) => i * 10),
  time: Array.from({ length: points }, (_, i) => i * 2),
  value: Array.from({ length: points }, (_, i) => Number((scale * Math.exp(-i / 40) + 0.05 * Math.sin(i)).toFixed(4))),
});
const series = {
  new: { 'train/loss': curve(200, 2), 'val/loss': curve(20, 2.2), lr: { points: 2, step: [0, 1990], time: [0, 398], value: [0.001, 0.0001] } },
  ref: { 'train/loss': curve(200, 2.5), 'val/loss': curve(20, 2.8) },
};

const output = (id, hexsha, is_running = false) => ({
  id, platform: 'linux', configurations: ['resnet50', { lr: 0.001 }], extra_parameters: {}, data: { sdk: { script: 'train.py' } },
  metrics: { 'train/loss': series[hexsha]['train/loss'].value.at(-1) },
  is_failed: false, is_pending: is_running, is_running, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'train/coco-mini', test_input_metadata: {},
});
const commit = (hexsha, batch_id, message, is_running) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: is_running ? 1 : 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha, is_running) },
  } },
});

// media: { new, ref }: the runs' media.jsonl, what they logged besides numbers
const setup = async (page, { is_running = false, media } = {}) => {
  const manifest = { ...(media ? { 'media.jsonl': { st_size: 500, md5: 'd' } } : {}), 'series.json': { st_size: 1000, md5: 'a' }, 'series.jsonl': { st_size: 9000, md5: 'b' }, 'model.onnx': { st_size: 5, md5: 'c' } };
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
    '/api/v1/commit/new': commit('new', 1, 'Lower learning rate', is_running),
    '/api/v1/commit/ref': commit('ref', 2, 'Reference', false),
    // running runs' files are listed by the server
    '/api/v1/output/1/manifest': manifest,
  };
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const hexsha = pathname.split('/')[4];
    if (pathname.endsWith('/manifest.outputs.json'))
      return route.fulfill({ json: { ...manifest, 'series.json': { st_size: 1000, md5: hexsha } } });
    if (pathname.endsWith('/series.json'))
      return route.fulfill({ json: { format: 'qaboard-series', version: 1, started_at: 1700000000, series: series[hexsha] } });
    if (media && pathname.endsWith('/media.jsonl')) return route.fulfill({ body: media[hexsha] });
    return route.fulfill({ status: 404 });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=output-list`);
};

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

test("a run's logged series are plotted on its card, with the reference's", async ({ page }) => {
  await setup(page);
  const viewer = page.getByTestId('series-viewer');
  await expect(viewer).toBeVisible();
  await expect(viewer.getByText('3 series, logged over 6m 38s')).toBeVisible();
  // one plot per series, drawn by Plotly: the new run's line and the reference's on the same axes
  await expect(viewer.locator('.js-plotly-plot')).toHaveCount(3);
  const loss = viewer.locator('.js-plotly-plot').filter({ hasText: 'train/loss' });
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(2);
  // the reference didn't log the learning rate
  await expect(viewer.locator('.js-plotly-plot').filter({ has: page.locator('.gtitle', { hasText: /^lr$/ }) }).locator('.scatterlayer .trace')).toHaveCount(1);
  await expect(viewer.getByText('Live')).toHaveCount(0);

  // options are kept in the page's address, for all the cards
  await viewer.getByText('Log scale').click();
  await expect(page).toHaveURL(/controls=.*series.*log/);
  await viewer.getByLabel('Horizontal axis').selectOption('time');
  await expect(loss.locator('.xtitle')).toHaveText('seconds');
});

test('a running run is marked as live', async ({ page }) => {
  await setup(page, { is_running: true });
  const viewer = page.getByTestId('series-viewer');
  await expect(viewer.getByText('Live')).toBeVisible();
  await expect(viewer.locator('.js-plotly-plot')).toHaveCount(3);
});

// Plotly doesn't run in jsdom: only a browser can click its plots
test('clicking a series plot moves the logged media to that step, and the plots mark it', async ({ page }) => {
  const histogram = (step, i) => JSON.stringify({ _step: step, _time: 1700000000 + step, key: 'weights/fc1', kind: 'histogram', index: 0, bins: [-2, -1, 0, 1, 2], counts: [1, 5 + i, 6, 2] });
  const logged = steps => steps.map(histogram).join('\n');
  await setup(page, { media: { new: logged([0, 1000, 1990]), ref: logged([0, 500, 1990]) } });
  const step = page.getByTestId('media-step');
  const plot = page.getByTestId('series-viewer').locator('.js-plotly-plot').filter({ hasText: 'train/loss' });
  // Plotly loads with the first plot, then draws one at a time: slow on a busy machine
  await expect(page.getByTestId('series-viewer').locator('.js-plotly-plot .scatterlayer')).toHaveCount(3, { timeout: 15_000 });
  // a line across the plot, where the media are: by default at their last step
  const cursor = () => plot.evaluate(gd => gd.layout.shapes?.map(shape => shape.x0));
  await expect(step).toHaveText('1990');
  await expect.poll(cursor).toEqual([1990]);
  await expect(plot.locator('.shapelayer path')).toHaveCount(1);

  const click = async at => {
    const position = await plot.evaluate((gd, at) => {
      const { xaxis, yaxis } = gd._fullLayout;
      return { x: xaxis.d2p(at), y: yaxis._length / 2 };
    }, at);
    // Plotly's clicks are on the point it last found under the mouse, which it looks for at most every 50 ms or so:
    // a click right after a move would be on the previous one
    const area = plot.locator('.nsewdrag').first();
    await expect(async () => {
      await page.mouse.move(0, 0);
      await area.hover({ position });
      await expect.poll(() => plot.evaluate(gd => gd._hoverdata?.[0]?.x), { timeout: 1000 }).toBe(at);
    }).toPass();
    await area.click({ position });
  };
  // the media's last step before the one clicked
  await click(1200);
  await expect(step).toHaveText('1000');
  await expect(page).toHaveURL(/media_step.*1200/);
  await expect.poll(cursor).toEqual([1000]);
  // or the reference's. Within 300ms of the last click, Plotly would see a double-click
  await page.waitForTimeout(400);
  await click(700);
  await expect(step).toHaveText('500');
  await expect.poll(cursor).toEqual([500]);
});

// The Summary view: all the runs' series on the same plots
const sweep = async page => {
  const lrs = [0.1, 0.01, 0.001];
  const run = (id, lr, i) => ({
    ...output(id, 'new'), id, configurations: ['resnet50', { lr, optimizer: i < 2 ? 'adamw' : 'sgd' }], output_dir_url: `/s/mnt/qaboard/sweep-${i}/output`,
  });
  const batch = { id: 1, label: 'default', data: {}, valid_outputs: 3, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
                  outputs: Object.fromEntries(lrs.map((lr, i) => [10 + i, run(10 + i, lr, i)])) };
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
    '/api/v1/commit': { ...commit('new', 1, 'Learning rate sweep', false), batches: { default: batch } },
  };
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const index = Number(pathname.split('/')[4].split('-')[1]);
    if (!pathname.endsWith('/series.json')) return route.fulfill({ status: 404 });
    return route.fulfill({ json: { format: 'qaboard-series', version: 1, started_at: 1700000000, series: {
      'train/loss': curve(200, 2 + index), 'val/loss': curve(20, 2.2 + index),
    } } });
  });
  await page.goto(`/${project}/commit/new?selected_views=summary`);
};

test("the Summary plots all the runs' series together, and people pick the runs", async ({ page }) => {
  await sweep(page);
  const comparison = page.getByTestId('series-comparison');
  await expect(comparison.getByText('3 runs, 2 series')).toBeVisible();
  const loss = comparison.locator('.js-plotly-plot').filter({ has: page.locator('.gtitle', { hasText: 'train/loss' }) });
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(3);
  // runs are named by what tells them apart
  await expect(comparison.getByRole('button', { name: 'Hide lr=0.1 · optimizer=adamw' })).toBeVisible();

  // hovering a run brings its line forward: the others fade, without the plots being drawn again
  await comparison.getByRole('button', { name: 'Hide lr=0.01 · optimizer=adamw' }).hover();
  await expect(loss.locator('.scatterlayer .trace').first()).toHaveCSS('opacity', '0.12');
  await expect(loss.locator('.scatterlayer .trace').nth(1)).toHaveCSS('opacity', '1');
  await page.mouse.move(0, 0);
  await expect(loss.locator('.scatterlayer .trace').first()).toHaveCSS('opacity', '1');

  await comparison.getByRole('button', { name: 'Hide lr=0.1 · optimizer=adamw' }).click();
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(2);
  await expect(comparison.getByText('2 of 3 runs, 2 series')).toBeVisible();
  await comparison.getByRole('button', { name: 'Show all' }).click();

  await comparison.getByLabel('Color the runs by').selectOption('optimizer');
  await comparison.getByRole('button', { name: 'Show only optimizer = sgd' }).click();
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(1);
});
