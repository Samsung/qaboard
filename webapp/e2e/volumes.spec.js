// The volume viewer on the commit page, against a mocked API: NIfTI volumes made here (the new run's, the
// reference's, their label maps and a ground truth), and files it can't read.
import { gzipSync } from 'node:zlib';
import { test, expect } from '@playwright/test';

const project = 'group/repo';
const visualization = { name: 'Scan', path: 'volume.nii.gz', path_labels: 'labels.nii.gz', path_groundtruth: 'labels.truth.nii', label_names: { 1: 'Lesion' } };
const qatools_config = { outputs: { visualizations: [visualization] } };

const output = (id, hexsha) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'scans/case-1.nii', test_input_metadata: {},
});
const commit = (hexsha, batch_id, message) => ({
  // without a branch: the reference is called by its id, "ref"
  id: hexsha, hexsha, project_id: project, branch: '', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha) },
  } },
});

// NIfTI-1, little endian: 16 x 12 x 8 voxels of 1 x 1 x 2 mm
const dims = [16, 12, 8];
const nifti = (value_at, { type = 'int16' } = {}) => {
  const [code, bytes] = { int16: [4, 2], uint8: [2, 1] }[type];
  const header = Buffer.alloc(352);
  header.writeInt32LE(348, 0);
  [3, ...dims, 1, 1, 1, 1].forEach((n, i) => header.writeInt16LE(n, 40 + 2 * i));
  header.writeInt16LE(code, 70);
  header.writeInt16LE(8 * bytes, 72);
  [1, 1, 1, 2].forEach((size, i) => header.writeFloatLE(size, 76 + 4 * i));
  header.writeFloatLE(352, 108);
  header.writeFloatLE(1, 112);
  header[123] = 2;  // mm
  header.write('n+1\0', 344, 'latin1');
  const body = Buffer.alloc(bytes * dims[0] * dims[1] * dims[2]);
  let i = 0;
  for (let z = 0; z < dims[2]; z++) for (let y = 0; y < dims[1]; y++) for (let x = 0; x < dims[0]; x++, i++) {
    if (bytes === 2) body.writeInt16LE(value_at(x, y, z), 2 * i);
    else body[i] = value_at(x, y, z);
  }
  return Buffer.concat([header, body]);
};
// each voxel says where it is
const scan = nifti((x, y, z) => x + 10 * y + 100 * z);
// label 1: a box, smaller in the new run; label 2 only in the reference
const box = (x, y, z, margin) => x >= 6 + margin && x < 13 - margin && y >= 2 + margin && y < 8 - margin && z >= 2 && z < 6;
const labels = margin => nifti((x, y, z) => (box(x, y, z, margin) ? 1 : !margin && x < 3 && y < 3 && z < 3 ? 2 : 0), { type: 'uint8' });
const files = {
  new: { 'volume.nii.gz': gzipSync(scan), 'labels.nii.gz': gzipSync(labels(1)), 'labels.truth.nii': labels(0) },
  ref: { 'volume.nii.gz': gzipSync(scan), 'labels.nii.gz': gzipSync(labels(0)) },
  broken: { 'volume.nii.gz': Buffer.from('<html>Not a volume, but long enough to be one: '.padEnd(600, '.')) },
  large: { 'volume.nii.gz': (() => {
    const header = Buffer.from(scan.subarray(0, 352));
    [2048, 2048, 500].forEach((n, i) => header.writeInt16LE(n, 42 + 2 * i));
    return gzipSync(header);
  })() },
  empty: {},
};

const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config },
  '/api/v1/project/branches': ['master'],
  ...Object.fromEntries(Object.keys(files).map((hexsha, i) => [`/api/v1/commit/${hexsha}`, commit(hexsha, i + 1, hexsha)])),
};

const setup = async (page, commit_id = 'new', reference = 'ref') => {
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
  await page.goto(`/${project}/commit/${commit_id}?reference=${reference}&selected_views=visualizations`);
};

// A checksum of what a pane drew
const drawn = canvas => canvas.evaluate(node => {
  const { data } = node.getContext('2d').getImageData(0, 0, node.width, node.height);
  let checksum = 0;
  for (let i = 0; i < data.length; i += 4) checksum = (checksum * 31 + data[i] * 7 + data[i + 1] * 3 + data[i + 2]) % 1000000007;
  return checksum;
});

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

test('compares volumes slice by slice, with their labels and the ground truth', async ({ page }) => {
  await setup(page);
  const viewer = page.locator('.volume-viewer');
  await expect(viewer).toHaveAttribute('data-state', 'ready');
  // the new run's three slices, and the reference's
  await expect(viewer.locator('canvas')).toHaveCount(6);
  await expect(viewer).toContainText('16 × 12 × 8 voxels · 1 × 1 × 2 mm · int16');
  const readout = viewer.locator('.volume-readout');
  // the middle of the volume, the same voxel on both sides
  await expect(readout).toContainText('x 8, y 6, z 4');
  await expect(readout).toContainText('8, 6, 8 mm');
  await expect(readout).toContainText('468468');
  // (the reference is named like its commit here) the labels, with what they take: 5 x 4 x 4 voxels of 2 mm³ in the new run, 7 x 6 x 4 in the reference and the truth
  const chips = viewer.locator('.volume-labels button');
  await expect(chips).toHaveText(['Lesion', '2']);
  // volumes in new, ref and the ground truth, the scan's mean and deviation in new and ref, Dice of new and ref
  const cells = label => viewer.locator(`.volume-labels tr[data-label="${label}"] td`);
  await expect(cells(1)).toHaveText(['160 mm³', '336 mm³', '336 mm³', '404 ± 112', '404 ± 113', '0.645', '1.000']);
  await expect(cells(2)).toHaveText(['none', '54 mm³', '54 mm³', '', '111 ± 82', '0.000', '1.000']);
  await expect(readout).toContainText('Label new: Lesion · ref: Lesion · ground truth: Lesion');

  // click a voxel of the new run's XY slice: 4 voxels right of the middle and 2 above, where only the reference found the box
  const xy = viewer.locator('canvas[data-plane="xy"]').first();
  const box = await xy.boundingBox();
  const scale = Math.min(box.width / 16, box.height / 12);
  const before = await drawn(xy);
  await page.mouse.click(box.x + box.width / 2 + 4.5 * scale, box.y + box.height / 2 - 1.5 * scale);
  await page.mouse.move(0, 0);
  await expect(readout).toContainText('At the crosshair x 12, y 4, z 4');
  await expect(readout).toContainText('452452');
  await expect(readout).toContainText('Label new: none · ref: Lesion · ground truth: Lesion');
  await expect.poll(() => drawn(xy)).not.toBe(before);

  // the wheel and the keyboard go through the slices
  await xy.hover();
  await page.mouse.wheel(0, 100);
  await expect(readout).toContainText('z 5');
  await xy.focus();
  await page.keyboard.press('PageDown');
  await page.keyboard.press('ArrowLeft');
  await page.mouse.move(0, 0);
  await expect(readout).toContainText('At the crosshair x 11, y 4, z 4');
  // a label's chip goes to its middle
  await chips.nth(1).click();
  await expect(readout).toContainText('At the crosshair x 1, y 1, z 1');
  await expect(readout).toContainText('Label new: none · ref: 2 · ground truth: 2');

  // one slice, the sides next to each other; the window and the overlays change what is drawn
  await viewer.locator('.bp6-segmented-control button', { hasText: /^XZ$/ }).click();
  await expect(viewer.locator('canvas')).toHaveCount(2);
  const xz = viewer.locator('canvas[data-plane="xz"]').first();
  let last = await drawn(xz);
  const changes = async () => {
    await expect.poll(() => drawn(xz)).not.toBe(last);
    last = await drawn(xz);
  };
  await page.getByLabel('Highest value of the window').fill('200');
  await page.getByLabel('Highest value of the window').press('Enter');
  await changes();
  await page.getByRole('button', { name: 'Auto' }).click();
  await changes();
  await page.getByLabel('Colormap').selectOption('viridis');
  await changes();
  await chips.nth(0).click();
  await changes();
  await viewer.locator('.volume-overlays').getByText('Ground truth').click();
  await changes();
  await viewer.locator('.volume-overlays').getByText("ref's outlines on new").click();
  await changes();
  await viewer.locator('.volume-overlays').getByText('Labels', { exact: true }).click();
  await changes();
  await page.getByRole('button', { name: 'Zoom in' }).click();
  await changes();
  await page.getByRole('button', { name: 'Fit' }).click();
  await changes();
});

test('shows the new volume alone when the reference has none', async ({ page }) => {
  await setup(page, 'new', 'empty');
  const viewer = page.locator('.volume-viewer');
  await expect(viewer).toHaveAttribute('data-state', 'ready');
  await expect(viewer.locator('canvas')).toHaveCount(3);
  await expect(viewer.locator('.volume-labels tr[data-label="1"] td')).toHaveText(['160 mm³', '336 mm³', '404 ± 112', '0.645']);
});

test('says why it can\'t show a file', async ({ page }) => {
  await setup(page, 'broken', 'empty');
  await expect(page.locator('.output-card').first()).toContainText('Could not load volume.nii.gz: This is not a NIfTI file');
  await setup(page, 'large', 'empty');
  await expect(page.locator('.output-card').first()).toContainText('too large to show: 2048 × 2048 × 500 voxels');
});
