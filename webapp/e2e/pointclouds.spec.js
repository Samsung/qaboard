// The point cloud viewer on the commit page, against a mocked API: a map of a room (the new run's and the
// reference's) and its ground truth, made here as binary PCD files; and a binary_compressed file as Open3D writes it.
import { readFileSync } from 'node:fs';
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const visualization = { name: 'Map', path: 'map.pcd', path_groundtruth: 'map.truth.pcd' };
const qatools_config = { outputs: { style: { width: '840px' }, visualizations: [visualization] } };

const output = (id, hexsha) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'warehouse/sequence.yaml', test_input_metadata: {},
});
const commit = (hexsha, batch_id, message, config = qatools_config) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config: config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha) },
  } },
});

// A room: the floor, two walls and a shelf. The new map put the shelf 1.5 m away; the reference's is right.
const room = ({ shelf_shift = 0, noise = 0, seed = 1 }) => {
  let state = seed;
  const random = () => (state = (state * 16807) % 2147483647) / 2147483647 - 0.5;
  const points = [];
  for (let x = 0; x < 10; x += 0.1) for (let y = 0; y < 8; y += 0.2) points.push([x, y, 0]);
  for (let x = 0; x < 10; x += 0.1) for (let z = 0; z < 3; z += 0.1) points.push([x, 8, z]);
  for (let y = 0; y < 8; y += 0.1) for (let z = 0; z < 3; z += 0.1) points.push([0, y, z]);
  for (let x = 4; x < 7; x += 0.05) for (let z = 0; z < 2; z += 0.05) points.push([x + shelf_shift, 3, z]);
  return points.map(([x, y, z]) => [x + noise * random(), y + noise * random(), z + noise * random(), z / 3]);
};
// binary PCD: x y z intensity, float32
const pcd = points => {
  const header = ['VERSION 0.7', 'FIELDS x y z intensity', 'SIZE 4 4 4 4', 'TYPE F F F F', 'COUNT 1 1 1 1',
    `WIDTH ${points.length}`, 'HEIGHT 1', 'VIEWPOINT 0 0 0 1 0 0 0', `POINTS ${points.length}`, 'DATA binary', ''].join('\n');
  const body = Buffer.alloc(16 * points.length);
  points.forEach((p, i) => p.forEach((v, k) => body.writeFloatLE(v, 16 * i + 4 * k)));
  return Buffer.concat([Buffer.from(header), body]);
};
const files = {
  new: { 'map.pcd': pcd(room({ shelf_shift: 1.5, noise: 0.02 })), 'map.truth.pcd': pcd(room({})) },
  ref: { 'map.pcd': pcd(room({ noise: 0.02, seed: 2 })) },
  compressed: { 'map.pcd': readFileSync(new URL('../../tests/fixtures/pointclouds/open3d.binary_compressed.pcd', import.meta.url)) },
};
const points = files.ref['map.pcd'].toString('latin1').match(/POINTS (\d+)/)[1];

const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commit/new': commit('new', 1, 'New'),
  '/api/v1/commit/ref': commit('ref', 2, 'Reference'),
  '/api/v1/commit/compressed': commit('compressed', 3, 'Compressed', { outputs: { visualizations: [{ name: 'Map', path: 'map.pcd' }] } }),
};

const setup = async (page, commit_id = 'new') => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const hexsha = pathname.split('/')[4];
    const name = pathname.split('/').at(-1);
    if (name === 'manifest.outputs.json')
      return route.fulfill({ json: Object.fromEntries(Object.entries(files[hexsha] ?? {}).map(([file, body]) => [file, { st_size: body.length, md5: `${hexsha}-${file}` }])) });
    if (files[hexsha]?.[name]) return route.fulfill({ body: files[hexsha][name], contentType: 'application/octet-stream' });
    return route.fulfill({ status: 404, body: 'Not found' });
  });
  await page.goto(`/${project}/commit/${commit_id}?reference=ref&selected_views=output-list`);
};

// What the 3D view drew: how many pixels aren't transparent, and a checksum of them
const drawn = canvas => canvas.evaluate(webgl => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => {
  const copy = document.createElement('canvas');
  copy.width = webgl.width;
  copy.height = webgl.height;
  const context = copy.getContext('2d');
  context.drawImage(webgl, 0, 0);
  const { data } = context.getImageData(0, 0, copy.width, copy.height);
  let pixels = 0;
  let checksum = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (!data[i + 3]) continue;
    pixels++;
    checksum = (checksum * 31 + data[i] * 7 + data[i + 1] * 3 + data[i + 2] + i) % 1000000007;
  }
  resolve({ pixels, checksum });
}))));

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

test('compares point clouds with the ground truth: colors, views, side by side', async ({ page }) => {
  await setup(page);
  const viewer = page.locator('.pointcloud-viewer');
  await expect(viewer).toHaveAttribute('data-state', 'ready');
  await expect(viewer.locator('.pointcloud-layer-reference')).toContainText(`${Number(points).toLocaleString('en-US')} points`);
  await expect(viewer.locator('.pointcloud-layer-groundtruth')).toContainText('ground truth');
  const canvas = page.getByLabel('Point clouds, in 3D');
  await expect.poll(async () => (await drawn(canvas)).pixels).toBeGreaterThan(5000);
  const first = await drawn(canvas);

  // hide the reference: fewer points drawn
  await viewer.locator('.pointcloud-layer-reference').click();
  await expect.poll(async () => (await drawn(canvas)).checksum).not.toBe(first.checksum);
  await viewer.locator('.pointcloud-layer-reference').click();

  // colored by distance to the ground truth: the shelf moved by 1.5 m, the reference's is where it should be
  await page.getByLabel('Color the points by').selectOption('groundtruth');
  const stats = viewer.locator('.pointcloud-distance-stats');
  await expect(stats).toHaveCount(2);
  const max = async k => Number((await stats.nth(k).textContent()).match(/max ([\d.]+)/)[1]);
  await expect(stats.nth(0)).toContainText('new:');
  expect(await max(0)).toBeGreaterThan(1);    // the new map's shelf
  expect(await max(1)).toBeLessThan(0.1);     // the reference's
  await expect(page.getByLabel('Highest value colored')).toBeVisible();
  const by_distance = await drawn(canvas);
  expect(by_distance.checksum).not.toBe(first.checksum);

  // a range people choose
  await page.getByLabel('Highest value colored').fill('0.5');
  await page.getByLabel('Highest value colored').press('Enter');
  await expect.poll(async () => (await drawn(canvas)).checksum).not.toBe(by_distance.checksum);
  await page.getByRole('button', { name: 'Auto' }).click();

  // intensity and height through a colormap
  await page.getByLabel('Color the points by').selectOption('intensity');
  await page.getByLabel('Colormap').selectOption('turbo');
  await expect(page.getByLabel('Lowest value colored')).toBeVisible();

  // views
  const before = await drawn(canvas);
  await page.getByRole('button', { name: 'Top' }).click();
  await expect.poll(async () => (await drawn(canvas)).checksum).not.toBe(before.checksum);
  await page.getByRole('button', { name: 'Reset view' }).click();

  // side by side: one camera, two halves
  await page.getByRole('radio', { name: 'Side by side' }).click();
  await expect(viewer).toContainText('and ground truth');
  await expect.poll(async () => (await drawn(canvas)).checksum).not.toBe(before.checksum);
  await expect(viewer).toContainText('Grid cells: 1');
});

test('reads binary_compressed PCD files', async ({ page }) => {
  await setup(page, 'compressed');
  const viewer = page.locator('.pointcloud-viewer');
  await expect(viewer).toHaveAttribute('data-state', 'ready');
  await expect(viewer.locator('.pointcloud-layer-new')).toContainText('60 points');
  await page.getByLabel('Color the points by').selectOption('rgb');
  await expect.poll(async () => (await drawn(page.getByLabel('Point clouds, in 3D'))).pixels).toBeGreaterThan(20);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('fits the screen, also once turned, and turns with a finger', async ({ page, browserName }) => {
    await setup(page);
    const viewer = page.locator('.pointcloud-viewer');
    await expect(viewer).toHaveAttribute('data-state', 'ready');
    const canvas = page.getByLabel('Point clouds, in 3D');
    const box = () => canvas.boundingBox();
    // the project asks for a wider view
    expect((await box()).width).toBeLessThanOrEqual(390);
    expect((await box()).height).toBeLessThanOrEqual((await box()).width + 0.1);
    expect(await viewer.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    await expect.poll(async () => (await drawn(canvas)).pixels).toBeGreaterThan(2000);

    await canvas.scrollIntoViewIfNeeded();
    const before = await drawn(canvas);
    const { x, y, width, height } = await box();
    const [middle_x, middle_y] = [x + width / 2, y + height / 2];
    if (browserName === 'chromium') {
      const touch = await page.context().newCDPSession(page);
      const at = (type, dx) => touch.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x: middle_x + dx, y: middle_y }] });
      await at('touchStart', 0);
      for (const dx of [20, 50, 90]) await at('touchMove', dx);
      await at('touchEnd');
    } else {
      // Playwright only taps there: a finger's events, without what the browser does with them (scrolling)
      const at = (type, dx) => canvas.dispatchEvent(type, { pointerId: 2, pointerType: 'touch', isPrimary: true, button: type === 'pointermove' ? -1 : 0, buttons: type === 'pointerup' ? 0 : 1, clientX: middle_x + dx, clientY: middle_y });
      await canvas.evaluate(element => { element.setPointerCapture = () => {}; element.releasePointerCapture = () => {}; });
      await at('pointerdown', 0);
      for (const dx of [20, 50, 90]) await at('pointermove', dx);
      await at('pointerup', 90);
    }
    await expect.poll(async () => (await drawn(canvas)).checksum).not.toBe(before.checksum);

    await page.setViewportSize({ width: 844, height: 390 });
    await expect.poll(async () => (await box()).width).toBeGreaterThan(600);
    expect((await box()).width).toBeLessThanOrEqual(844);
    // the page can be scrolled from above and below it
    await expect.poll(async () => (await box()).height).toBeLessThan(300);
  });
});
