// The viewer of fields on the commit page, against a mocked API: a NumPy array with a known difference, and the files the
// usual libraries write (tests/fixtures/fields/), read in the worker with the real libraries.
import fs from 'node:fs';
import path from 'node:path';
import { test, expect } from '@playwright/test';

const project = 'group/repo';
const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../tests/fixtures/fields', name));
const paths = ['temperature.npy', 'forecast.nc', 'elevation.tif', 'sky.fits'];
const visualizations = paths.map(file => ({ name: file, path: file, default_hidden: true }));
const qatools_config = { outputs: { visualizations } };

// 64 x 48 values: column + 100 * row. The new run's has +5 in a block, and a value missing
const npy = is_new => {
  const [width, height] = [64, 48];
  const text = `{'descr': '<f4', 'fortran_order': False, 'shape': (${height}, ${width}), }`;
  const header = Buffer.from(`\x93NUMPY\x01\x00\x00\x00${text.padEnd(117)}\n`, 'latin1');
  header.writeUInt16LE(118, 8);
  const data = Float32Array.from({ length: width * height }, (_, i) => {
    const [x, y] = [i % width, Math.floor(i / width)];
    if (is_new && x === 2 && y === 2) return NaN;
    return x + 100 * y + (is_new && x >= 28 && x < 36 && y >= 20 && y < 28 ? 5 : 0);
  });
  return Buffer.concat([header, Buffer.from(data.buffer)]);
};
const files = {
  new: { 'temperature.npy': npy(true), 'forecast.nc': fixture('xarray.nc'), 'elevation.tif': fixture('rasterio.tiled.tif'), 'sky.fits': fixture('astropy.fits') },
  ref: { 'temperature.npy': npy(false), 'forecast.nc': fixture('xarray.classic.nc'), 'sky.fits': fixture('astropy.scaled.fits.gz') },
};

const output = (id, hexsha) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'plates/case-1', test_input_metadata: {},
});
const commit = (hexsha, batch_id) => ({
  // without a branch: the reference is called by its id, "ref"
  id: hexsha, hexsha, project_id: project, branch: '', committer_name: 'Alice', message: hexsha,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha) },
  } },
});
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commit/new': commit('new', 1),
  '/api/v1/commit/ref': commit('ref', 2),
};
const open = async (page, shown) => {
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
      return route.fulfill({ json: Object.fromEntries(Object.entries(files[hexsha]).map(([file, body]) => [file, { st_size: body.length, md5: `${hexsha}-${file}` }])) });
    if (files[hexsha]?.[name]) return route.fulfill({ body: files[hexsha][name], contentType: 'application/octet-stream' });
    return route.fulfill({ status: 404, body: 'Not found' });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=visualizations&${new URLSearchParams({ controls: JSON.stringify({ show: { [shown]: true } }) })}`);
  const viewer = page.locator('.field-viewer');
  await expect(viewer).toHaveAttribute('data-state', 'ready');
  return viewer;
};

// The color drawn at a share of the width and height of a canvas
const color = (canvas, x, y) => canvas.evaluate((node, at) => {
  const [r, g, b] = node.getContext('2d').getImageData(Math.floor(node.width * at[0]), Math.floor(node.height * at[1]), 1, 1).data;
  return { r, g, b };
}, [x, y]);

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

test('shows how far a field is from the reference, in its own values', async ({ page }) => {
  const viewer = await open(page, 'temperature.npy');
  const summary = viewer.getByTestId('field-difference');
  await expect(summary).toContainText('largest +5');
  await expect(summary).toContainText('at column 28 row 20');
  await expect(summary).toContainText('1 only in ref');
  await expect(viewer.getByLabel('Values: value of the last color')).toHaveValue('4763');

  await viewer.getByText('Difference', { exact: true }).click();
  const difference = viewer.locator('.qiv-diff-pane canvas').first();
  // red where new is higher, nearly white where they're the same
  await expect.poll(async () => { const { r, b } = await color(difference, 0.5, 0.5); return r > 80 && r > 2 * b; }).toBe(true);
  const { r, g, b } = await color(difference, 0.8, 0.8);
  expect(Math.min(r, g, b)).toBeGreaterThan(220);

  // the values under the pointer: new, the reference, and their difference
  const box = await difference.boundingBox();
  await page.mouse.move(box.x + box.width * 32.5 / 64, box.y + box.height * 24.5 / 48);
  await expect(viewer.locator('[data-side="a"]')).toHaveText('new 2437');
  await expect(viewer.locator('[data-side="b"]')).toHaveText('ref 2432');
  await expect(viewer.locator('[data-side="difference"]')).toHaveText('Δ +5');
  await page.mouse.move(box.x + box.width * 2.5 / 64, box.y + box.height * 2.5 / 48);
  await expect(viewer.locator('[data-side="a"]')).toHaveText('new missing');
  await expect(viewer.locator('[data-side="difference"]')).toHaveText('Δ none');
});

test('reads NetCDF, whichever way its rows are written, and steps along time', async ({ page }) => {
  const viewer = await open(page, 'forecast.nc');
  // the same values: one file is NetCDF-4 from the south, the other a classic one from the north
  await expect(viewer.getByTestId('field-difference')).toContainText('the same values');
  await viewer.getByRole('slider', { name: 'time' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(viewer).toContainText('2024-01-01 06:00');
  await expect(viewer).toContainText('1 missing in new');
  await viewer.getByLabel('Variable').selectOption('orography');
  await expect(viewer.getByLabel('Values: value of the last color')).toHaveValue('34');
});

test('reads elevations in a .tif, that can still show as an image', async ({ page }) => {
  const viewer = await open(page, 'elevation.tif');
  await expect(viewer).toContainText('1 missing');
  await expect(viewer.getByLabel('Values: value of the last color')).toHaveValue('3934');
  await expect(page.getByRole('button', { name: 'Show as image' })).toBeVisible();
});

test("doesn't compare with another variable, and says it", async ({ page }) => {
  const viewer = await open(page, 'sky.fits');
  await expect(viewer).toContainText('ref has no SCI');
  await expect(viewer.getByTestId('field-difference')).toHaveCount(0);
});
