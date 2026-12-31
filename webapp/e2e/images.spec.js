// The image viewer on the commit page, against a mocked API and IIIF image server.
import { test, expect } from './fixtures/test';

import { info, tile } from './fixtures/iiif';

const project = 'group/repo';
const default_config = { outputs: { visualizations: [{ name: 'Output', path: 'image.png' }] } };

// A gradient. The new image has a dark square the reference doesn't have.
const size = { width: 512, height: 384 };
// An image's label once its size is known: the label gives the size in its tooltip (on the label itself only when the
// images' sizes differ)
const loadedLabel = (scope, name) => scope.getByRole('button', { name, exact: true }).and(scope.locator('[title*="512×384"]'));
const square = (x, y) => x >= 100 && x < 140 && y >= 100 && y < 140;
const images = {
  new: { ...size, pixel: (x, y) => square(x, y) ? [20, 20, 20] : [x >> 1, y >> 1, 128] },
  ref: { ...size, pixel: (x, y) => [x >> 1, y >> 1, 128] },
  // the runs' inputs (test_input_database)
  input: { ...size, pixel: (x, y) => [x >> 2, y >> 2, 64] },
};
// the image of a file of a run: stages/denoise.png is the inverted image
const imageOf = (hexsha, file) => file === 'stages/denoise.png'
  ? { ...size, pixel: (x, y) => images[hexsha].pixel(x, y).map(v => 255 - v) }
  : images[hexsha];

// a run of the commit: `run` names its input (A by default), and its folder (hexsha-run)
const output = (id, hexsha, metadata = {}, run = null) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}${run ? `-${run}` : ''}/output`,
  test_input_database: '/mnt/database', test_input_path: `images/${run ?? 'A'}.png`, test_input_metadata: metadata, test_input_public_id: `input${(run ?? 'A').toLowerCase()}`.padEnd(16, 'x'),
});
// the runs' ids: the batch's, or batch * 100 + their index
const runOutputs = (hexsha, batch_id, metadata, runs) => Object.fromEntries(runs.length === 1 && !runs[0]
  ? [[batch_id, output(batch_id, hexsha, metadata)]]
  : runs.map((run, i) => [batch_id * 100 + i, output(batch_id * 100 + i, hexsha, typeof metadata === 'function' ? metadata(run) : metadata, run)]));
// the commit of a run's folder (hexsha-run)
const hexshaOf = folder => folder.split('-')[0];
const commit = (hexsha, batch_id, message, metadata, qatools_config, runs = [null]) => ({
  // without a branch: the reference is called by its id, "ref"
  id: hexsha, hexsha, project_id: project, branch: '', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: runs.length, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: runOutputs(hexsha, batch_id, metadata, runs),
  } },
});

// differences: by run, the largest difference the server finds, for the regions where they differ (none: identical),
// after diff_delay ms. eight_bit: the image's own values are 8-bit RGB (else 10-bit)
// raw images: the images through a GBRG Bayer CFA, 10-bit with a black level of 64. Only the reference's reader knows it.
const RAW_GAINS = { R: 0.5, G: 1, B: 0.7 };
const rawValue = (image, x, y) => {
  const color = 'GBRG'[2 * (y % 2) + (x % 2)];
  return 64 + Math.round(4 * image.pixel(x, y)['RGB'.indexOf(color)] * RAW_GAINS[color]);
};
const RAW_SENSOR = { cfa: { pattern: 'GBRG', block: 1 }, bit_depth: 10, white_level: 1023, black_level: 64, fields: { pattern: 'GBRG', imageType: 'UI10', pedestal: 64 } };

// metadata: of the runs' inputs, or run => its own. slow: ms before some paths are answered, by the end of the path
const setup = async (page, { metadata = {}, manifests, qatools_config = default_config, runs, differences = {}, diff_delay = 0, eight_bit = false, raw = false, signed_in = true, annotations = null, own_annotations = {}, media = null, slow = {} } = {}) => {
  const api = {
    '/api/v1/config': annotations ? { annotation_sources: [{ id: 'iqe', label: 'IQE', group_noun: 'workspace' }] } : {},
    ...(annotations ? { '/api/v1/output/image/annotations/iqe': annotations } : {}),
    '/api/v1/user/me/': signed_in ? { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' } : { is_authenticated: false },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
    '/api/v1/commit/new': commit('new', 1, 'New', metadata, qatools_config, runs),
    '/api/v1/commit/ref': commit('ref', 2, 'Reference', metadata, qatools_config, runs),
    // QA-Board's annotations, by input
    '/api/v1/inputs/annotated': { inputs: Object.keys(own_annotations) },
    ...Object.fromEntries(Object.entries(own_annotations).map(([input, answer]) => [`/api/v1/inputs/${input}/annotations`, answer])),
  };
  const pixel_requests = [];
  const diff_requests = [];
  const annotation_requests = [];
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  const wait = async ({ pathname }) => {
    const slow_path = Object.keys(slow).find(end => pathname.endsWith(end));
    if (slow_path) await new Promise(resolve => setTimeout(resolve, slow[slow_path]));
  };
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    await wait(url);
    // The image's "raw" values: 10-bit
    // Where they differ: a square, as much as `differences` says
    if (url.pathname === '/api/v1/output/image/diff') {
      const body = route.request().postDataJSON();
      diff_requests.push(body);
      const run = body.output_dir_url_new.split('/')[4].split('-')[1];
      const value = differences[run];
      if (diff_delay) await new Promise(resolve => setTimeout(resolve, diff_delay));
      // the square's difference is 20 pixels wide
      const fits = (!body.min_size || body.min_size <= 20) && (!body.max_size || body.max_size >= 20);
      return route.fulfill({ json: value && fits ? [{ x: 90, y: 90, w: 60, h: 60, peak_x: 120, peak_y: 120, value, diff: 1, spot: { x: 110, y: 110, w: 20, h: 20 } }] : [] });
    }
    if (url.pathname === '/api/v1/output/image/pixels') {
      const [, , , , folder, , ...file] = url.searchParams.get('image_url').split('/');
      const image = imageOf(hexshaOf(folder), file.join('/'));
      const [x, y, w, h] = ['x', 'y', 'w', 'h'].map(k => Number(url.searchParams.get(k)));
      pixel_requests.push({ x, y, w, h });
      const [cw, ch] = [Math.min(w, image.width - x), Math.min(h, image.height - y)];
      if (raw) {
        const data = Uint16Array.from({ length: cw * ch }, (_, i) => rawValue(image, x + (i % cw), y + Math.floor(i / cw)));
        return route.fulfill({
          body: Buffer.from(data.buffer),
          contentType: 'application/octet-stream',
          headers: {
            'X-Pixels-Dtype': 'uint16', 'X-Pixels-Shape': `${ch},${cw}`, 'X-Pixels-Mode': 'I;16',
            ...(hexshaOf(folder) === 'ref' ? { 'X-Pixels-Sensor': JSON.stringify(RAW_SENSOR) } : {}),
          },
        });
      }
      const values = Array.from({ length: ch }, (_, j) => Array.from({ length: cw }, (_, i) => image.pixel(x + i, y + j).map(v => eight_bit ? v : 4 * v)));
      const mode = eight_bit ? 'RGB' : 'RGB;10';
      if (url.searchParams.get('format') === 'binary')
        return route.fulfill({
          body: Buffer.from((eight_bit ? Uint8Array : Uint16Array).from(values.flat(2)).buffer),
          contentType: 'application/octet-stream',
          headers: { 'X-Pixels-Dtype': eight_bit ? 'uint8' : 'uint16', 'X-Pixels-Shape': `${ch},${cw},3`, 'X-Pixels-Mode': mode },
        });
      return route.fulfill({ json: { values, meta: { mode } } });
    }
    // like a server that doesn't analyze images: the viewer reads their pixels
    if (url.pathname === '/api/v1/output/image/analysis' || url.pathname === '/api/v1/output/image/highlight')
      return route.fulfill({ status: 404, json: { error: 'Not Found' } });
    if (url.pathname.endsWith('/annotations')) annotation_requests.push(url.pathname.split('/')[4]);
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => url.pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', async route => {
    const { pathname } = new URL(route.request().url());
    await wait({ pathname });
    const hexsha = hexshaOf(pathname.split('/')[4]);
    if (pathname.endsWith('/manifest.outputs.json'))
      return route.fulfill({ json: manifests?.[hexsha] ?? { 'image.png': { st_size: 1000, md5: hexsha } } });
    // what the runs logged
    if (media && pathname.endsWith('/media.jsonl')) return route.fulfill({ body: media[hexsha] });
    return route.fulfill({ status: 404 });
  });
  await page.route('**/iiif/2/**', async route => {
    const { pathname } = new URL(route.request().url());
    await wait({ pathname });
    const [identifier, ...request] = pathname.replace(/^\/iiif\/2\//, '').split('/');
    const path = decodeURIComponent(identifier);
    const [, , folder, , ...file] = path.split('/');
    const image = path.startsWith('mnt/database/') ? images.input : imageOf(hexshaOf(folder), file.join('/'));
    if (request.join('/') === 'info.json') return route.fulfill({ json: info(identifier, image) });
    return route.fulfill({ body: tile(request.join('/'), image), contentType: 'image/png' });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=output-list`);
  return { pixel_requests, diff_requests, annotation_requests };
};

// Another page of the app, without reloading it
const navigate = (page, url) => page.evaluate(url => {
  history.pushState({}, '', url);
  dispatchEvent(new PopStateEvent('popstate'));
}, url);

const errors = [];
// the 404s of the server that doesn't analyze images (setup), which the browser logs
const unanalyzed = msg => /\/api\/v1\/output\/image\/(analysis|highlight)\?/.test(msg.location()?.url ?? '');
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && !unanalyzed(msg) && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

const zoom = async page => parseFloat(await page.locator('.qiv-zoom').textContent());
// The zoom once its animation is over
const settledZoom = async page => {
  let last = null;
  await expect.poll(async () => {
    const previous = last;
    last = await zoom(page);
    return last === previous;
  }, { intervals: [250] }).toBe(true);
  return last;
};

// The panel comes into view when it opens, smoothly: on a busy machine, it starts late, and its box looks settled before.
// Wait for it before anything else: Playwright's clicks scroll too, which stops it halfway (people's clicks don't)
const inView = panel => expect(panel).toBeInViewport({ ratio: 0.99 });

// The box of an element once it stopped moving (e.g. the page scrolling)
const settledBox = async locator => {
  let last = null;
  await expect.poll(async () => {
    const box = await locator.boundingBox();
    const same = !!last && box.x === last.x && box.y === last.y;
    last = box;
    return same;
  }).toBe(true);
  return last;
};

// How many pixels of a canvas are drawn (dark: and dark), in a region given in fractions of its size
const countPixels = (canvas, [x0, y0, x1, y1], dark) => canvas.evaluate((canvas, [x0, y0, x1, y1, dark]) => {
  const copy = document.createElement('canvas');
  copy.width = canvas.width;
  copy.height = canvas.height;
  const context = copy.getContext('2d');
  context.drawImage(canvas, 0, 0);
  const data = context.getImageData(x0 * canvas.width, y0 * canvas.height, (x1 - x0) * canvas.width, (y1 - y0) * canvas.height).data;
  let count = 0;
  for (let i = 0; i < data.length; i += 4)
    if (data[i + 3] > 128 && (!dark || data[i] + data[i + 1] + data[i + 2] < 150)) count++;
  return count;
}, [x0, y0, x1, y1, dark]);
const darkPixels = (canvas, region) => countPixels(canvas, region, true);

test("the page doesn't jump while the commit, its reference and the images load", async ({ page }) => {
  await page.addInitScript(() => {
    window.shifts = [];
    new PerformanceObserver(list => {
      for (const { value, hadRecentInput, startTime, sources } of list.getEntries())
        if (!hadRecentInput) window.shifts.push({ value, at: Math.round(startTime), moved: sources.map(({ node }) => (node?.outerHTML ?? node?.textContent ?? '').slice(0, 80)) });
    }).observe({ type: 'layout-shift', buffered: true });
  });
  await setup(page, {
    runs: ['A', 'B', 'C'],
    slow: { '/api/v1/config': 300, '/api/v1/project': 350, '/commit/new': 200, '/commit/ref': 450, 'manifest.outputs.json': 200, 'info.json': 200 },
  });
  await expect(loadedLabel(page, 'ref').first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  // under 0.1 is "good" for browsers. It was 0.19 here before the page kept room for what loads
  const shifts = await page.evaluate(() => window.shifts);
  expect(shifts.reduce((sum, { value }) => sum + value, 0), JSON.stringify(shifts, null, 1)).toBeLessThan(0.1);
});

test('compares images side by side, with a wipe, toggling, and as their difference', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await expect(loadedLabel(page, 'ref')).toBeVisible();

  // the values under the pointer: displayed, and the image's own from the server
  const stage = page.locator('.qiv-stage');
  const box = await stage.boundingBox();
  const pane_width = (box.width - 4) / 2;
  await page.mouse.move(box.x + pane_width * 120 / 512, box.y + box.height * 120 / 384);
  const readout = page.locator('.qiv-readout');
  await expect(readout).toContainText(/x 1[12]\d y 1[12]\d/);
  // the image's own values (10-bit), and the displayed ones
  await expect(readout).toContainText('image 80 80 80 RGB;10');
  await expect(readout).toContainText('display 20 20 20');
  await expect(readout).toContainText('Δ image −');

  // the difference: dark where the square is, nothing elsewhere
  await page.getByRole('radio', { name: 'Difference' }).click();
  const diff = page.locator('canvas.qiv-diff');
  await expect.poll(() => darkPixels(diff, [0.2, 0.27, 0.27, 0.36])).toBeGreaterThan(100);
  await expect.poll(() => darkPixels(diff, [0.6, 0.6, 0.9, 0.9])).toBe(0);
  // saved in the URL, for links
  await expect(page).toHaveURL(/image_mode.*difference/);
  await page.getByLabel('How to compute the difference').selectOption('deltaE');
  await expect(page.locator('.qiv-legend')).toContainText('ΔE 2000');
  await expect(page).toHaveURL(/deltaE/);

  // wipe: drag the divider
  await page.getByRole('radio', { name: 'Wipe' }).click();
  const divider = page.getByRole('separator', { name: 'Wipe' });
  const stage_box = await stage.boundingBox();
  const divider_box = await divider.boundingBox();
  await page.mouse.move(divider_box.x + divider_box.width / 2, divider_box.y + divider_box.height / 2);
  await page.mouse.down();
  await page.mouse.move(stage_box.x + stage_box.width * 0.75, divider_box.y + divider_box.height / 2, { steps: 5 });
  await page.mouse.up();
  await expect(divider).toHaveAttribute('aria-valuenow', /^7[4-6]$/);

  // single: a click or t shows the other image, then the first again, and stays in single mode
  await page.getByRole('radio', { name: 'Single' }).click();
  await expect(page.locator('.qiv-label')).toHaveText(/^new/);
  await stage.click({ position: { x: 50, y: 50 } });
  await expect(page.locator('.qiv-label')).toHaveText(/^ref(?!erence)/);
  await expect(page.getByRole('button', { name: /^Show the new image/ })).toBeVisible();
  await page.keyboard.press('t');
  await expect(page.locator('.qiv-label')).toHaveText(/^new/);
  await expect(page.getByRole('radio', { name: 'Single' })).toHaveAttribute('aria-checked', 'true');
  await expect(page.locator('.qiv-diff-pane')).toHaveCount(0);

  // the keyboard picks the mode of the viewer under the mouse
  await page.keyboard.press('1');
  await expect(page.getByRole('radio', { name: 'Side by side' })).toHaveAttribute('aria-checked', 'true');
});

test('pins a pixel on click: its values stay while the mouse moves and modes change, until it leaves the viewer', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  const box = await page.locator('.qiv-pane').first().boundingBox();
  const readout = page.locator('.qiv-readout');
  await page.mouse.click(box.x + box.width * 120 / 512, box.y + box.height * 120 / 384);
  await expect(page.locator('.qiv-pin-chip')).toBeVisible();
  const pinned = (await readout.textContent()).match(/x \d+ y \d+/)[0];
  // elsewhere on the images: the values stay
  await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.8, { steps: 5 });
  await expect(readout).toContainText(pinned);
  // to the values, to select them
  const line = await readout.boundingBox();
  await page.mouse.move(line.x + 2, line.y + line.height / 2, { steps: 5 });
  await page.mouse.down();
  await page.mouse.move(line.x + 200, line.y + line.height / 2, { steps: 5 });
  await page.mouse.up();
  expect(await page.evaluate(() => String(window.getSelection()))).toContain(pinned);
  // to the toolbar, to switch modes, and back on the images: still pinned
  await page.getByRole('radio', { name: 'Wipe' }).click();
  await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.8, { steps: 5 });
  await expect(page.locator('.qiv-pin-chip')).toBeVisible();
  await expect(readout).toContainText(pinned);
  await page.getByRole('radio', { name: 'Side by side' }).click();
  // out of the viewer, and back on the images: it follows the pointer
  const viewer = await page.locator('.qiv').first().boundingBox();
  await page.mouse.move(viewer.x + viewer.width / 2, viewer.y + viewer.height + 40, { steps: 5 });
  await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.8, { steps: 10 });
  await expect(page.locator('.qiv-pin-chip')).toHaveCount(0);
  await expect(readout).not.toContainText(pinned);
  // Esc
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.locator('.qiv-pin-chip')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.qiv-pin-chip')).toHaveCount(0);
});

test('shows the difference between the images, or alone', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await page.getByRole('radio', { name: 'Difference' }).click();

  // new | difference | reference
  const diff_pane = page.locator('.qiv-diff-between');
  await expect(diff_pane).toBeVisible();
  const [a, diff, b] = await Promise.all([
    loadedLabel(page, 'new').boundingBox(),
    diff_pane.boundingBox(),
    loadedLabel(page, 'ref').boundingBox(),
  ]);
  expect(a.x).toBeLessThan(diff.x);
  expect(diff.x + diff.width).toBeLessThan(b.x);
  await expect(page.locator('.qiv-label-diff')).toHaveText('difference');
  await expect.poll(() => darkPixels(page.locator('canvas.qiv-diff'), [0.2, 0.27, 0.27, 0.36])).toBeGreaterThan(100);

  // hovering the difference: the pixel's values, and a cross on both images
  await page.mouse.move(diff.x + diff.width * 120 / 512, diff.y + diff.height * 120 / 384);
  await expect(page.locator('.qiv-readout')).toContainText(/x 1[12]\d y 1[12]\d/);
  await expect(page.locator('.qiv-crosshair')).toHaveCount(3);

  // the wheel on the difference zooms the images
  const before = await zoom(page);
  for (let i = 0; i < 3; i++) {
    await page.mouse.wheel(0, -100);
    await page.waitForTimeout(100);
  }
  await expect.poll(() => zoom(page)).toBeGreaterThan(before * 1.5);
  await expect(page.locator('.qiv-readout')).toContainText(/x 1[12]\d y 1[12]\d/);

  // Difference again: the difference alone, larger
  await page.getByRole('radio', { name: 'Difference' }).click();
  await expect(diff_pane).toHaveCount(0);
  await expect(loadedLabel(page, 'new')).toBeHidden();
  expect((await page.locator('.qiv-diff-pane').boundingBox()).width).toBeGreaterThan(1.5 * diff.width);
  await expect(page).toHaveURL(/alone/);
  await expect(page.locator('.qiv-label-diff')).toHaveText(/^\s*difference\s*new − ref\s*$/);
  // and back
  await page.keyboard.press('4');
  await expect(diff_pane).toBeVisible();
});

test('writes the values of the pixels on them when zoomed in', async ({ page }) => {
  const { pixel_requests } = await setup(page);
  const stage = page.locator('.qiv-stage');
  await expect(loadedLabel(page, 'new')).toBeVisible();
  const box = await stage.boundingBox();
  await page.mouse.move(box.x + box.width / 4, box.y + box.height / 2);
  const fit = await zoom(page);
  // three lines of values need about 40 screen pixels per image pixel
  for (let i = 0; i < 10; i++) await page.keyboard.press('+');
  await expect.poll(() => zoom(page)).toBeGreaterThan(45 * fit);
  // the image's own values are fetched for the region in view
  await expect.poll(() => pixel_requests.some(r => r.w * r.h > 100)).toBe(true);
  const values = page.locator('canvas.qiv-pixel-values').first();
  await expect.poll(() => countPixels(values, [0, 0, 1, 1])).toBeGreaterThan(200);
  // fetched by tiles of 64x64
  expect(pixel_requests.every(r => r.w <= 64 && r.h <= 64)).toBe(true);
  await expect(page.locator('.qiv-values-badge')).toHaveText('RGB;10');
  // or the displayed ones
  await page.getByRole('button', { name: 'Pixel values' }).click();
  await page.getByRole('radio', { name: /^Displayed values/ }).check();
  await expect(page.locator('.qiv-values-badge')).toHaveText('displayed values, 8-bit');
  await page.keyboard.press('Escape');
  // hidden with p, and back
  await page.mouse.move(box.x + box.width / 4, box.y + box.height / 2);
  await page.keyboard.press('p');
  await expect.poll(() => countPixels(values, [0, 0, 1, 1])).toBe(0);
  await expect(page.locator('.qiv-values-badge')).toHaveCount(0);
  await page.keyboard.press('p');
  await expect(page.locator('.qiv-values-badge')).toHaveText('displayed values, 8-bit');
});

test('analyzes the view: histogram, row and column profiles, statistics, and remembers the view', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  const box = await page.locator('.qiv-pane').first().boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.keyboard.press('a');
  await expect(page.getByRole('radio', { name: 'Histogram' })).toBeChecked();
  // opening the panel scrolls the page to it
  await inView(page.locator('.qiv-analysis-wrap'));

  // the values along the row and column under the pointer: blue is 128, away from the square
  await page.getByRole('radio', { name: 'Row / column' }).click();
  await expect(page.locator('.qiv-profile')).toHaveCount(2);
  await page.getByLabel('Profiles of').selectOption('pointer');
  const here = await settledBox(page.locator('.qiv-pane').first());
  await page.mouse.move(here.x + here.width * 300 / 512, here.y + here.height * 300 / 384);
  await expect(page.locator('.qiv-profile-title').first()).toContainText(/Row (29\d|30[0-4])(?!\d)/);
  await expect(page.locator('.qiv-profile-readout').first()).toContainText('B 128.0 / 128.0');
  // hovering a profile shows its column on the images
  await page.locator('.qiv-profile-plot').first().hover();
  await expect(page.locator('.qiv-guide-x')).toHaveCount(2);

  // the square is dark in the new image only
  await page.getByRole('radio', { name: 'Statistics' }).click();
  const blue = page.locator('.qiv-stats-table tbody tr').filter({ has: page.locator('th', { hasText: /^B$/ }) });
  const min = row => row.locator('td').nth(4);
  await expect(min(blue)).toHaveText('20');
  await expect(min(blue.locator('xpath=following-sibling::tr[1]'))).toHaveText('128');

  // the view picked last opens next time
  await page.reload();
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await page.getByRole('button', { name: /analysis of the view/ }).click();
  await expect(page.getByRole('radio', { name: 'Statistics' })).toBeChecked();
});

test('fits each curve on its own, counts the pixels at a value, and makes the histogram taller', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await page.getByRole('button', { name: /analysis of the view/ }).click();
  await expect(page.getByRole('radio', { name: 'Histogram' })).toBeChecked();
  await inView(page.locator('.qiv-analysis-wrap'));
  const plot = page.locator('.qiv-histogram-plot');
  const drawn = () => plot.locator('canvas').evaluate(canvas => canvas.toDataURL());
  await expect.poll(async () => (await drawn()).length).toBeGreaterThan(2000);

  // each curve to its own highest bin: drawn otherwise
  const shared = await drawn();
  await plot.getByRole('button', { name: 'fit each' }).click();
  await expect(plot.getByRole('button', { name: 'fit each' })).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(drawn).not.toBe(shared);

  // hovering a value: the share of the pixels drawn at it, and how many
  const box = await settledBox(plot);
  await page.mouse.move(box.x + box.width * 128.5 / 256, box.y + box.height / 2);
  await expect(page.locator('.qiv-histogram-readout')).toContainText(/^128/);
  await expect(page.locator('.qiv-histogram-readout')).toContainText(/%\s\([\d,]+\)/);

  // taller, then back
  const height = box.height;
  await plot.getByRole('button', { name: 'Taller histogram' }).click();
  await expect.poll(async () => (await plot.boundingBox()).height).toBeGreaterThan(2 * height);
  await plot.getByRole('button', { name: 'Shorter histogram' }).click();
  await expect.poll(async () => (await plot.boundingBox()).height).toBe(height);

  // the image values too: how many of the values of each channel are in a bin
  await page.getByRole('radio', { name: 'Image values' }).click();
  const values = page.locator('.qiv-image-histogram-plot');
  await expect(values.getByRole('button', { name: 'fit each' })).toBeVisible();
  // until the analysis is done: the sensor's card shows above, the histogram moves
  let at = null;
  let dx = 0;
  await expect(async () => {
    await values.scrollIntoViewIfNeeded();
    at = await values.boundingBox();
    await page.mouse.move(at.x + at.width / 2 + (dx++ % 3), at.y + at.height / 2);
    await expect(page.locator('.qiv-image-histogram .qiv-histogram-readout')).toContainText(/%\s\([\d,]+\)/, { timeout: 500 });
  }).toPass();
  await values.getByRole('button', { name: 'Taller histogram' }).click();
  await expect.poll(async () => (await values.boundingBox()).height).toBeGreaterThan(at.height);
});

test('analyzes raw images by channel of their CFA, from their metadata or guessed from the pixels', async ({ page }) => {
  await setup(page, { raw: true });
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await page.getByRole('button', { name: /analysis of the view/ }).click();
  await page.getByRole('radio', { name: 'Statistics' }).click();
  await page.getByRole('radio', { name: 'Image values' }).click();
  const card = page.locator('.qiv-sensor');
  // the new image has no metadata: guessed, red and blue in an order we can't know
  await expect(card.locator('.qiv-sensor-title')).toContainText(/(GRBG|GBRG) · Bayer/);
  await expect(card.locator('.qiv-sensor-title .qiv-source')).toHaveText('guessed');
  await expect(card).toContainText('10-bit');
  // the reference's reader knows
  await expect(card.locator('.qiv-sensor-other')).toContainText('ref: GBRG · Bayer');
  await expect(card.locator('.qiv-sensor-other .qiv-source').first()).toHaveText('metadata');
  await expect(card.locator('.qiv-sensor-other')).toContainText('black 64');
  // the same sensor: use what the reference's metadata says
  await card.getByRole('button', { name: /^use its .*black level 64/ }).click();
  await expect(card.locator('.qiv-sensor-title')).toContainText('GBRG · Bayer');
  await expect(card.locator('.qiv-sensor-facts')).toContainText('black 64');
  // the statistics of each channel, without the black level: red has half the gain of green, in a scene where red
  // averages 128 and green 96
  const table = page.locator('.qiv-stats-table');
  await expect(table).toContainText('Gr');
  await expect(page.locator('.qiv-ratio', { hasText: 'R/G' }).first()).toContainText(/0\.6[67]\d/);
  // or set it: remembered for the project
  await card.getByRole('button', { name: 'Sensor' }).click();
  await page.getByLabel('Black level').fill('60');
  await page.getByLabel('Black level').press('Enter');
  await expect(card.locator('.qiv-sensor-facts')).toContainText('black 60');
  await page.keyboard.press('Escape');
  await page.reload();
  await expect(loadedLabel(page, 'new')).toBeVisible();
  await page.getByRole('button', { name: /analysis of the view/ }).click();
  await expect(page.getByRole('radio', { name: 'Image values' })).toBeChecked();
  await expect(card.locator('.qiv-sensor-title')).toContainText('GBRG · Bayer');
  await expect(card.locator('.qiv-sensor-title .qiv-source')).toHaveText('yours');
  // the panel opened small, while it read the images' values: it's in view with what it shows now
  await inView(page.locator('.qiv-analysis-wrap'));
  await expect(card.locator('.qiv-sensor-facts')).toContainText('black 60');
});

test('reads the displayed value of the pixel it names, also on the edges of pixels', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  const pane = page.locator('.qiv-pane').first();
  const box = await pane.boundingBox();
  // zoomed on the dark square's left edge (x = 100)
  await page.mouse.move(box.x + box.width * 100 / 512, box.y + box.height * 120 / 384);
  for (let i = 0; i < 4; i++) await page.keyboard.press('+');
  await expect.poll(() => zoom(page)).toBeGreaterThan(300);
  await page.waitForTimeout(1000);
  const readout = page.locator('.qiv-readout');
  const values = /new image (\d+) (\d+) (\d+) RGB;10 display (\d+) (\d+) (\d+)/;
  // across the edge, a fraction of a pixel at a time: the image's values (10-bit, 4x) are those of the color shown
  for (let dx = -12; dx <= 12; dx += 1.3) {
    await page.mouse.move(box.x + box.width * 100 / 512 + dx, box.y + box.height * 120 / 384 + dx / 3);
    await expect(readout).toContainText(values);
    const [, r, g, b, dr, dg, db] = (await readout.textContent()).match(values).map(Number);
    expect([dr, dg, db], `at ${dx}`).toEqual([r / 4, g / 4, b / 4]);
  }
});

test('shows one set of values for 8-bit images', async ({ page }) => {
  await setup(page, { eight_bit: true });
  await expect(loadedLabel(page, 'new')).toBeVisible();
  // zoomed out, the screen blends the pixels with their neighbors: their displayed values differ a bit
  const box = await page.locator('.qiv-pane').first().boundingBox();
  await page.mouse.move(box.x + box.width * 0.47, box.y + box.height * 0.45);
  const readout = page.locator('.qiv-readout');
  await expect(readout).toContainText(/x \d+ y \d+ new/);
  const [x, y] = (await readout.textContent()).match(/x (\d+) y (\d+)/).slice(1).map(Number);
  // the image's values: the gradient's
  await expect(readout).toContainText(`new ${x >> 1} ${y >> 1} 128 ref ${x >> 1} ${y >> 1} 128`);
  await expect(readout).not.toContainText('display');
  await expect(readout).not.toContainText('RGB');
});

test('keeps the zoom of the cards that people scroll away from', async ({ page }) => {
  await setup(page, { runs: ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I'] });
  const card = page.locator('.output-card[data-run]').first();
  await expect(loadedLabel(card, 'new')).toBeVisible();
  const zoom_of_card = async () => parseFloat(await card.locator('.qiv-zoom').textContent());
  const before = await zoom_of_card();
  const viewer = card.locator('.openseadragon-container').first();
  await viewer.hover();
  for (let i = 0; i < 4; i++) await page.keyboard.press('+');
  await expect.poll(zoom_of_card).toBeGreaterThan(before * 1.5);
  // its animation is over
  let zoomed = 0;
  await expect.poll(async () => { const last = zoomed; zoomed = await zoom_of_card(); return last === zoomed; }, { intervals: [250] }).toBe(true);
  // the same viewer, not one like it
  await viewer.evaluate(element => { element.is_the_same = true; });

  const last = page.locator('.output-card[data-run]').last();
  await last.scrollIntoViewIfNeeded();
  await page.mouse.move(5, 300);
  await expect(loadedLabel(last, 'new')).toBeInViewport();
  await expect(card).not.toBeInViewport();
  await card.scrollIntoViewIfNeeded();
  expect(await zoom_of_card()).toBe(zoomed);
  expect(await viewer.evaluate(element => element.is_the_same)).toBe(true);
});

test('keeps the zoom of a card when the runs are sorted, its section folded, or a filter leaves it out', async ({ page }) => {
  await setup(page, { runs: ['A', 'B', 'C', 'D'], metadata: run => ({ scene: run < 'C' ? 'day' : 'night' }) });
  const url = `/${project}/commit/new?reference=ref&selected_views=output-list`;
  const card = page.locator('.output-card[data-output-id="101"]');
  await expect(loadedLabel(card, 'new')).toBeVisible();
  const viewer = card.locator('.openseadragon-container').first();
  const zoom_of_card = async () => parseFloat(await card.locator('.qiv-zoom').textContent());
  // ("–" until the viewer knows its zoom)
  await expect.poll(zoom_of_card).toBeGreaterThan(0);
  const before = await zoom_of_card();
  await viewer.hover();
  for (let i = 0; i < 4; i++) await page.keyboard.press('+');
  await expect.poll(zoom_of_card).toBeGreaterThan(before * 1.5);
  let zoomed = 0;
  await expect.poll(async () => { const last = zoomed; zoomed = await zoom_of_card(); return last === zoomed; }, { intervals: [250] }).toBe(true);
  await viewer.evaluate(element => { element.is_the_same = true; });
  const is_kept = async () => {
    await expect(card).toBeVisible();
    expect(await viewer.evaluate(element => element.is_the_same)).toBe(true);
    expect(await zoom_of_card()).toBe(zoomed);
  };

  const headers = page.locator('.qa-runs-section-toggle');
  await expect(headers).toHaveCount(0);
  await navigate(page, `${url}&group_by=meta.scene`);
  await expect(headers).toHaveCount(2);
  await is_kept();
  await navigate(page, `${url}&sort_by=psnr`);
  await expect(headers).toHaveCount(0);
  await is_kept();
  await navigate(page, `${url}&group_by=meta.scene`);
  await expect(headers).toHaveCount(2);
  await is_kept();
  await headers.first().click();
  await expect(card).toHaveCount(0);
  await headers.first().click();
  await is_kept();
  for (const filter of ['A.png', 'nothing like it']) {
    await navigate(page, `${url}&filter=${encodeURIComponent(filter)}`);
    await expect(card).toHaveCount(0);
    // the shortcuts don't go to a viewer that nobody sees, even the last one used
    await page.keyboard.press('+');
  }
  await navigate(page, url);
  await is_kept();
});

test('the cards follow the width of the window, also those that nobody scrolled to', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 1000 });
  await setup(page, { runs: ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I'] });
  const cards = page.locator('.output-card[data-run]');
  await expect(loadedLabel(cards.first(), 'new')).toBeVisible();
  await expect(page.locator('.output-card.qa-unseen').first()).toBeAttached();
  // browsers draw a bit further than what we load: once back at the top, they skip cards whose width they know
  await page.evaluate(() => window.scrollTo(0, 300));
  await page.waitForTimeout(300);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
  const widths = () => cards.evaluateAll(elements => elements.map(e => Math.round(e.getBoundingClientRect().width)));
  const [wide] = await widths();
  await page.setViewportSize({ width: 1000, height: 1000 });
  await expect.poll(async () => Math.max(...await widths())).toBeLessThan(wide - 150);
  await page.setViewportSize({ width: 1400, height: 1000 });
  await expect.poll(async () => Math.min(...await widths())).toBe(wide);
});

test('keeps the zoom when the file shown changes', async ({ page }) => {
  const files = { 'stages/denoise.png': { st_size: 1000, md5: 'a' }, 'stages/sharpen.png': { st_size: 1000, md5: 'b' } };
  await setup(page, {
    qatools_config: { outputs: { visualizations: [{ name: 'Output', path: 'stages/:stage.png' }] } },
    manifests: { new: files, ref: { 'stages/denoise.png': { st_size: 1000, md5: 'c' }, 'stages/sharpen.png': { st_size: 1000, md5: 'd' } } },
  });
  await expect(loadedLabel(page, 'new')).toBeVisible();
  // where the stage is picked (the panel narrows the viewer)
  await page.getByRole('button', { name: 'Show the view options' }).click();
  await page.waitForTimeout(500);
  const box = await page.locator('.qiv-stage').boundingBox();
  // in the middle of an image's pixel, not at its edge: browsers place the image to a fraction of the screen's
  const [x, y] = [box.x + box.width / 4 + 2, box.y + box.height / 2 + 2];
  await page.mouse.move(x, y);
  for (let i = 0; i < 5; i++) await page.keyboard.press('+');
  const before = await settledZoom(page);
  expect(before).toBeGreaterThan(400);
  // the first stage, inverted
  await expect(page.locator('.qiv-readout')).toContainText('x 256 y 192 new image 508 636 508');
  // (the run's card has this option too)
  await page.getByRole('region', { name: 'Files to show' }).getByLabel('Stage', { exact: true }).selectOption('sharpen');
  // the same pixel is under the pointer, of the other stage
  await page.mouse.move(x + 1, y);
  await page.mouse.move(x, y);
  await expect(page.locator('.qiv-readout')).toContainText('x 256 y 192 new image 512 384 512');
  expect(await settledZoom(page)).toBe(before);
});

test('compares in full screen', async ({ page }) => {
  await setup(page);
  await expect(loadedLabel(page, 'new')).toBeVisible();
  // a tall screen (browsers don't resize a window in full screen)
  await page.setViewportSize({ width: 1280, height: 1024 });
  const before = await page.locator('.qiv-stage').boundingBox();
  // one full screen: the image viewer's. The run card has none of its own
  await expect(page.getByRole('button', { name: /full screen/i })).toHaveCount(1);
  await page.getByRole('button', { name: 'Full screen (f)' }).click();
  await expect.poll(() => page.evaluate(() => document.fullscreenElement?.classList.contains('qiv'))).toBe(true);
  // the images take the screen
  await expect.poll(async () => (await page.locator('.qiv-stage').boundingBox()).height).toBeGreaterThan(before.height);
  await page.getByRole('radio', { name: 'Wipe' }).click();
  await expect(page.getByRole('separator', { name: 'Wipe' })).toBeVisible();
  // on a tall screen, the difference goes under the images, where they're larger than in a row
  await page.getByRole('radio', { name: 'Difference' }).click();
  const diff = page.locator('.qiv-diff-between');
  await expect(diff).toBeVisible();
  await expect.poll(async () => (await diff.boundingBox()).y).toBeGreaterThan((await loadedLabel(page, 'new').boundingBox()).y + 300);
  await page.getByRole('button', { name: 'Exit full screen (f or Esc)' }).click();
  // in the card, in a row
  await expect.poll(async () => Math.abs((await diff.boundingBox()).y - (await page.locator('.qiv-pane').first().boundingBox()).y)).toBeLessThan(2);
  await expect.poll(() => page.evaluate(() => document.fullscreenElement)).toBe(null);
});

test('shows the regions of interest of the input', async ({ page }) => {
  await setup(page, { metadata: { roi: [{ x: 100, y: 100, w: 40, h: 40, label: 'Square' }, { x: 0, y: 0, w: 64, h: 48, label: 'Corner' }] } });
  const regions = page.locator('.qiv-regions');
  await expect(regions).toContainText('Presets');
  // the first is shown right away
  await expect(regions.getByRole('button', { name: /Square/ })).toHaveClass(/qiv-active/);
  await expect.poll(() => zoom(page)).toBeGreaterThan(500);
  await page.getByRole('button', { name: 'Next region' }).click();
  await expect(regions.getByRole('button', { name: /Corner/ })).toHaveClass(/qiv-active/);
  // the whole image again
  await regions.getByRole('button', { name: 'All', exact: true }).click();
  await expect.poll(() => zoom(page)).toBeLessThan(200);
});

// The annotations of the input in an annotation app: 2 workspaces, one the user's. The input is twice as large as the
// images shown: the annotations are scaled.
const ANNOTATIONS = {
  width: 1024, height: 768,
  groups: [
    { id: '1940', label: 'Benchmark night', detail: 'by bob', url: 'https://annotations.example.com/workspace/1940', users: ['bob'], mine: false },
    { id: '12', label: 'Halo review', detail: 'by alice', url: 'https://annotations.example.com/workspace/12', users: ['alice'], mine: true },
  ],
  annotations: [
    { id: '1', group: '12', x: 200, y: 200, w: 80, h: 80, label: 'Dark square', tags: ['DEFECT'], fields: { Importance: 'High', By: 'alice' }, url: 'https://annotations.example.com/workspace/12' },
    { id: '2', group: '12', x: 600, y: 80, w: 240, h: 160, label: 'Banding', fields: { Importance: 'Medium' } },
    { id: '3', group: '1940', x: 40, y: 500, w: 320, h: 200, label: 'Noise', fields: { Importance: 'Low', By: 'bob' } },
  ],
};

test("another app's annotations: a layer per workspace, remembered", async ({ page }) => {
  await setup(page, { annotations: ANNOTATIONS });
  // the layers button says there are some
  const button = page.getByRole('button', { name: /^Layers/ });
  await expect(button).toHaveText('2 sets of annotations');
  await button.click();
  const menu = page.getByRole('group', { name: 'Layers' });
  await menu.getByRole('checkbox', { name: 'Halo review yours 2' }).check();
  const outlines = page.locator('.qiv-pane').first().locator('.qiv-outline-line');
  await expect(outlines).toHaveCount(2);
  // on the dark square of the image (100, 100, 40x40 of 512x384), not where the input's coordinates would put it
  const pane = await page.locator('.qiv-pane').first().boundingBox();
  const square = await page.locator('.qiv-pane').first().locator('.qiv-outline-label', { hasText: 'Dark square' }).boundingBox();
  expect(Math.abs((square.x - pane.x) / pane.width - 100 / 512)).toBeLessThan(0.02);
  // the menu stays open
  await menu.getByRole('checkbox', { name: 'Benchmark night by bob 1' }).check();
  await expect(outlines).toHaveCount(3);
  await page.keyboard.press('Escape');
  // one annotation, and what it is
  await page.locator('.qiv-pane').first().locator('.qiv-outline-label', { hasText: 'Dark square' }).click();
  await expect(page.locator('.qiv-region-details')).toContainText('DEFECT');
  await expect(page.locator('.qiv-region-details')).toContainText('Halo review');
  await expect(page.locator('.qiv-region-details').getByRole('link', { name: 'Open in IQE' })).toHaveAttribute('href', 'https://annotations.example.com/workspace/12');
  // remembered
  await page.reload();
  await expect(outlines).toHaveCount(3);
});

// The sets of annotations on the inputs of runs A and B; C has none
const set = (id, name, fields) => ({ id, public_id: `set${name.replace(/[^a-z]/g, '')}`.padEnd(16, 'x').slice(0, 16), name, kind: 'everyone', shared: true, mine: false, color: null, color_index: id, created_by: { id: 2, user_name: 'bob', full_name: 'Bob B' }, ...fields });
const annotation = (id, set_id, x, label, description = '') => ({ id, public_id: `annotation${id}`.padEnd(16, 'x'), set_id, region: { type: 'bbox', x, y: 60, w: 60, h: 60, image_width: 512, image_height: 384 }, labels: [label], description, version: 1 });
const FLAT = set(1, 'noise/flat'), TEXTURE = set(2, 'noise/texture'), TRUTH = set(3, 'truth/objects', { color: '#ff0000' });
const OWN_ANNOTATIONS = {
  inputaxxxxxxxxxx: { sets: [FLAT, TRUTH], annotations: [annotation(1, 1, 20, 'sky', 'Any grain is noise'), annotation(2, 3, 120, 'car')] },
  inputbxxxxxxxxxx: { sets: [FLAT, TEXTURE], annotations: [annotation(3, 1, 20, 'wall'), annotation(4, 2, 200, 'bark')] },
};

test('layers: turned on in one run, a set shows on all of them, and stays', async ({ page }) => {
  const { annotation_requests } = await setup(page, { runs: ['A', 'B', 'C'], own_annotations: OWN_ANNOTATIONS });
  const card = id => page.locator(`.output-card[data-output-id="${id}"]`);
  const outlines = id => card(id).locator('.qiv-pane').first().locator('.qiv-outline-line');
  const menu_of = async id => {
    await card(id).getByRole('button', { name: /^Layers/ }).click();
    return card(id).getByRole('group', { name: 'Layers' });
  };
  // nothing about the runs themselves: nothing shows, the list says what there is
  await expect(card(100).getByRole('button', { name: /^Layers/ })).toHaveText('2 sets of annotations');
  await expect(outlines(100)).toHaveCount(0);

  // one set, on every run at once
  await (await menu_of(100)).getByRole('checkbox', { name: /^noise\/flat by Bob B 1/ }).check();
  await expect(outlines(100)).toHaveCount(1);
  await card(101).scrollIntoViewIfNeeded();
  await expect(outlines(101)).toHaveCount(1);
  // a run whose input has none of it: listed with 0, and the server isn't asked
  await card(102).scrollIntoViewIfNeeded();
  await expect((await menu_of(102)).getByRole('checkbox', { name: 'noise/flat 0' })).toBeChecked();
  expect([...new Set(annotation_requests)].sort()).toEqual(['inputaxxxxxxxxxx', 'inputbxxxxxxxxxx']);
  await page.keyboard.press('Escape');

  // the whole namespace: the sets of the other runs too
  await card(101).scrollIntoViewIfNeeded();
  await (await menu_of(101)).getByRole('checkbox', { name: 'noise/', exact: true }).check();
  await expect(outlines(101)).toHaveCount(2);
  await page.keyboard.press('Escape');
  await card(100).scrollIntoViewIfNeeded();
  await expect(outlines(100)).toHaveCount(1);

  // what it is, where people point
  const box = await outlines(100).boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect(card(100).locator('.qiv-outline-tip').first()).toContainText('noise/flat · by Bob B');
  await expect(card(100).locator('.qiv-outline-tip').first()).toContainText('Any grain is noise');

  // in full screen
  await card(100).getByRole('button', { name: 'Full screen (f)' }).click();
  await expect(outlines(100)).toHaveCount(1);
  await page.getByRole('button', { name: 'Exit full screen (f or Esc)' }).click();

  // on another commit, and after a reload
  await navigate(page, `/${project}/commit/ref?reference=new&selected_views=output-list`);
  await expect(outlines(200)).toHaveCount(1);
  await page.reload();
  await expect(outlines(200)).toHaveCount(1);
  await card(201).scrollIntoViewIfNeeded();
  await expect(outlines(201)).toHaveCount(2);

  // back to the default
  await (await menu_of(201)).getByRole('menuitem', { name: 'Back to the default' }).click();
  await expect(outlines(201)).toHaveCount(0);
  await card(200).scrollIntoViewIfNeeded();
  await expect(outlines(200)).toHaveCount(0);
});

// The boxes the runs logged with a copy of their output
const logged = (...boxes) => `${JSON.stringify({ _step: 0, key: 'detections', kind: 'image', index: 0, path: 'media/detections/0_0.png', width: 512, height: 384, boxes })}\n`;
const found = (label, x, score) => ({ x, y: 60, w: 60, h: 60, label, score });
const with_media = md5 => ({ 'image.png': { st_size: 1000, md5 }, 'media/detections/0_0.png': { st_size: 1000, md5 }, 'media.jsonl': { st_size: 200, md5: `${md5}-media` } });

test("a detector's boxes on its output: what people hide is said, for all the runs, and a link shows the same", async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']).catch(() => {});
  await setup(page, {
    runs: ['A', 'B'], manifests: { new: with_media('new'), ref: with_media('ref') },
    media: { new: logged(found('car', 20, 0.9), found('person', 200, 0.8)), ref: logged(found('car', 24, 0.9)) },
  });
  // the image, not the Logged media view
  const viewer = id => page.locator(`.output-card[data-output-id="${id}"] .qiv`).first();
  const outlines = id => viewer(id).locator('.qiv-pane').first().locator('.qiv-outline-line');
  await expect(outlines(100)).toHaveCount(3);
  await viewer(100).getByRole('button', { name: /^Layers/ }).click();
  const menu = viewer(100).getByRole('group', { name: 'Layers' });
  await menu.getByRole('checkbox', { name: /^Boxes of ref/ }).uncheck();
  await menu.getByRole('button', { name: 'person 1' }).click();
  await page.keyboard.press('Escape');
  await expect(outlines(100)).toHaveCount(1);
  // on the other run too
  await viewer(101).scrollIntoViewIfNeeded();
  await expect(outlines(101)).toHaveCount(1);
  await expect(viewer(101).getByRole('status').filter({ hasText: 'Hidden' })).toContainText('Hidden: Boxes of ref (1) · person (1)');

  // a link with them
  await page.getByRole('button', { name: 'Copy a link to this page' }).click();
  await viewer(101).getByRole('status').getByRole('button', { name: 'Show' }).click();
  await expect(outlines(101)).toHaveCount(3);
  await navigate(page, `/${project}/commit/new?reference=ref&selected_views=output-list&layers=-logged-ref,-label:person`);
  await expect(outlines(100)).toHaveCount(1);
  await viewer(100).getByRole('button', { name: /^Layers/ }).click();
  await viewer(100).getByRole('menuitem', { name: 'Back to my own layers' }).click();
  await expect(outlines(100)).toHaveCount(3);
  expect(new URL(page.url()).searchParams.has('layers')).toBe(false);
});

test('finds where the images differ in all the runs, and ranks them', async ({ page }) => {
  const { diff_requests } = await setup(page, { runs: ['A', 'B', 'C'], differences: { A: 0.3, C: 0.05 } });
  const first = page.locator('.output-card[data-output-id="100"]');
  await expect(loadedLabel(first, 'new')).toBeVisible();
  await first.getByRole('button', { name: /^Layers|^Regions of interest/ }).click();
  await page.getByRole('menuitem', { name: 'Where they differ, in all 3 runs…' }).click();

  // the runs that differ most first
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Where the images differ, in 3 runs');
  await expect(dialog).toContainText('3 / 3 · 1 identical');
  const rows = dialog.locator('tbody tr');
  await expect(rows.nth(0)).toContainText('images/A.png');
  await expect(rows.nth(0)).toContainText('30.0%');
  await expect(rows.nth(1)).toContainText('images/C.png');
  await expect(rows.nth(1)).toContainText('5.0%');
  await expect(rows.nth(2)).toContainText('identical');
  expect(diff_requests.map(body => body.path)).toEqual(['image.png', 'image.png', 'image.png']);

  // go to a run: its viewer shows where its images differ
  await rows.nth(1).getByRole('button', { name: 'Show' }).click();
  await expect(dialog).toHaveCount(0);
  const card = page.locator('.output-card[data-output-id="102"]');
  await expect(card.locator('.qiv-regions')).toContainText('Where they differ: perceptual');
  await expect(card.locator('.qiv-region').first()).toContainText('#1 · 5.0%');
  // and so do the others, with what was found already
  await expect(first.locator('.qiv-region').first()).toContainText('#1 · 30.0% · 20×20 px');
  expect(diff_requests).toHaveLength(3);

  // only the small differences: the viewer searches again
  await first.getByLabel('Largest difference, in pixels').fill('10');
  await first.getByLabel('Largest difference, in pixels').press('Enter');
  await expect(first.locator('.qiv-regions')).toContainText('No difference of that size (≤ 10 px)');
  expect(diff_requests.at(-1)).toMatchObject({ max_size: 10, min_size: null });
  // the size is the project's: the other viewers that show where their images differ search again too
  await expect(page.locator('.qiv-regions', { hasText: 'No difference of that size' })).toHaveCount(3);
  await first.getByRole('button', { name: 'Any size' }).click();
  await expect(first.locator('.qiv-region').first()).toContainText('#1 · 30.0%');
  const requests = diff_requests.length;

  // on another page, nothing is compared until users ask
  await navigate(page, `/${project}/commit/ref?reference=new&selected_views=output-list`);
  const other = page.locator('.output-card[data-output-id="200"]');
  await expect(loadedLabel(other, 'new')).toBeVisible();
  await page.waitForTimeout(1000);
  await expect(page.locator('.qiv-region')).toHaveCount(0);
  expect(diff_requests).toHaveLength(requests);
  // back on the page, what was found shows again
  await page.goBack();
  await expect(first.locator('.qiv-region').first()).toContainText('#1 · 30.0%');
  expect(diff_requests).toHaveLength(requests);
});

test('logged out: says to sign in to those who ask for the images\' own values or for where they differ', async ({ page }) => {
  const { pixel_requests, diff_requests } = await setup(page, { runs: ['A', 'B'], differences: { A: 0.3 }, signed_in: false });
  const first = page.locator('.output-card[data-output-id="100"]');
  await expect(loadedLabel(first, 'new')).toBeVisible();
  // nothing until they ask
  await expect(first).not.toContainText('Sign in');
  await first.getByRole('button', { name: 'Pixel values' }).click();
  await expect(page.locator('.qiv-values-panel')).toContainText("Sign in (in the sidebar) to read the images' own values");
  await page.keyboard.press('Escape');
  await first.getByRole('button', { name: /^Layers|^Regions of interest/ }).click();
  // no search over all the runs
  await expect(page.getByRole('menuitem', { name: /in all 2 runs/ })).toHaveCount(0);
  await page.getByRole('menuitem', { name: 'Where they differ: perceptual' }).click();
  await expect(first.locator('.qiv-regions')).toContainText('Sign in (in the sidebar) to find where the images differ');
  // hovering shows the displayed values only, without asking the server. In an image: the stage's center is the gap
  // between the two
  await first.locator('.qiv-pane').first().hover();
  await expect(first.locator('.qiv-readout')).toContainText('x ');
  expect(pixel_requests).toHaveLength(0);
  expect(diff_requests).toHaveLength(0);
});

test('says which runs it compares, and which wait for their turn', async ({ page }) => {
  await setup(page, { runs: ['A', 'B', 'C', 'D', 'E'], differences: { A: 0.3 }, diff_delay: 1500 });
  const first = page.locator('.output-card').first();
  await expect(loadedLabel(first, 'new')).toBeVisible();
  await first.getByRole('button', { name: /^Layers|^Regions of interest/ }).click();
  await page.getByRole('menuitem', { name: 'Where they differ, in all 5 runs…' }).click();
  const dialog = page.getByRole('dialog');
  // 3 at a time
  await expect(dialog).toContainText('0 / 5 · comparing 3');
  await expect(dialog.locator('tbody tr', { hasText: 'comparing…' })).toHaveCount(3);
  await expect(dialog.locator('tbody tr', { hasText: 'waiting' })).toHaveCount(2);
  await expect(dialog).toContainText('3 / 5 · comparing 2');
  await expect(dialog).toContainText('5 / 5 · 4 identical');
});

// The labels of a card's images, from left to right
const labelsOf = async card => {
  const labels = await card.locator('.qiv-label:not(.qiv-label-diff)').evaluateAll(elements => elements
    .filter(e => e.getBoundingClientRect().width > 0 && getComputedStyle(e).visibility !== 'hidden')
    .map(e => [e.getBoundingClientRect().x, e.textContent.replace(/\d+×\d+$/, '').trim()]));
  return labels.sort((a, b) => a[0] - b[0]).map(([, text]) => text);
};

test('swaps or flips the images of every viewer of the page', async ({ page }) => {
  await setup(page, { runs: ['A', 'B'] });
  const [first, second] = [100, 101].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect(loadedLabel(second, 'new')).toBeVisible();
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  // t over one viewer swaps them all
  await first.locator('.qiv-pane').first().hover({ position: { x: 50, y: 50 } });
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(second)).toEqual(['ref', 'new']);
  await expect.poll(() => labelsOf(first)).toEqual(['ref', 'new']);
  // in difference mode, the difference stays in the middle
  await first.getByRole('radio', { name: 'Difference' }).click();
  await expect.poll(() => labelsOf(second)).toEqual(['ref', 'new']);
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  await expect(second.locator('.qiv-diff-between')).toBeVisible();
  // in single mode, a click on one image shows the other in all of them, then the first again
  await first.getByRole('radio', { name: 'Single' }).click();
  await expect.poll(() => labelsOf(second)).toEqual(['new']);
  await first.locator('.qiv-stage').click({ position: { x: 60, y: 60 } });
  await expect.poll(() => labelsOf(second)).toEqual(['ref']);
  await expect.poll(() => labelsOf(first)).toEqual(['ref']);
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(second)).toEqual(['new']);
  await expect.poll(() => labelsOf(first)).toEqual(['new']);
  for (const card of [first, second]) await expect(card.locator('.qiv-diff-pane')).toHaveCount(0);
});

test('takes the keys anywhere on the page, also while scrolling', async ({ page }) => {
  await setup(page, { runs: ['A', 'B'] });
  const [first, second] = [100, 101].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  // the mouse over no viewer, nothing focused
  await page.mouse.move(2, 300);
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(first)).toEqual(['ref', 'new']);
  await expect.poll(() => labelsOf(second)).toEqual(['ref', 'new']);
  await page.keyboard.press('3');
  await expect.poll(() => labelsOf(second)).toEqual(['ref']);
  // after using the toolbar of a viewer
  await second.getByRole('button', { name: /^Show the new image/ }).click();
  await expect.poll(() => labelsOf(second)).toEqual(['new']);
  await page.mouse.move(2, 300);
  await page.mouse.wheel(0, 200);
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(first)).toEqual(['ref']);
  await expect.poll(() => labelsOf(second)).toEqual(['ref']);
  // the arrows scroll the page, they don't change the mode
  await second.getByRole('radio', { name: 'Side by side' }).click();
  await page.keyboard.press('ArrowDown');
  await expect(second.getByRole('radio', { name: 'Side by side' })).toHaveAttribute('aria-checked', 'true');
});

test('compares with another file of the runs, in every run or one', async ({ page }) => {
  const files = { 'image.png': { st_size: 1000, md5: 'a' }, 'stages/denoise.png': { st_size: 1000, md5: 'b' }, 'notes.txt': { st_size: 10, md5: 'c' } };
  await setup(page, { runs: ['A', 'B'], manifests: { new: files, ref: { ...files, 'image.png': { st_size: 1000, md5: 'd' } } } });
  const [first, second] = [100, 101].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  // the run's other images, found by name
  await first.getByRole('button', { name: /vs ref/ }).click();
  await expect(first.getByRole('option')).toHaveText([/ref/, /^input/, /stages\/denoise\.png/]);
  await page.keyboard.type('denoise');
  await page.keyboard.press('Enter');
  // every run compares with its own file
  await expect.poll(() => labelsOf(first)).toEqual(['new · image.png', 'new stages/denoise.png']);
  await expect.poll(() => labelsOf(second)).toEqual(['new · image.png', 'new stages/denoise.png']);
  await expect(first.locator('.qiv-toast')).toHaveText('Comparing with new · stages/denoise.png in every run');
  // or only one, to spot-check it
  await second.getByRole('button', { name: /vs new · stages\/denoise\.png/ }).click();
  await second.getByRole('radio', { name: 'This run' }).click();
  await second.getByRole('option', { name: /ref/ }).click();
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  await expect.poll(() => labelsOf(first)).toEqual(['new · image.png', 'new stages/denoise.png']);
  await expect(second.getByRole('button', { name: /vs ref.*this run/ })).toBeVisible();
  // c goes back to the file, in that run only
  await second.locator('.qiv-pane').first().hover({ position: { x: 50, y: 50 } });
  await page.keyboard.press('c');
  await expect.poll(() => labelsOf(second)).toEqual(['new · image.png', 'new stages/denoise.png']);
  // all the runs again, back to their reference
  await first.getByRole('button', { name: /vs new · stages\/denoise\.png/ }).click();
  await first.getByRole('radio', { name: 'All runs' }).click();
  await first.getByRole('option', { name: /ref/ }).click();
  await expect.poll(() => labelsOf(first)).toEqual(['new', 'ref']);
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
});

test("compares with the reference's other files, instead of the same file or next to it", async ({ page }) => {
  const files = { 'image.png': { st_size: 1000, md5: 'a' }, 'stages/denoise.png': { st_size: 1000, md5: 'b' } };
  const tiles = new Set();
  page.on('request', request => {
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path.endsWith('stages/denoise.png/info.json')) tiles.add(path.split('/')[5]);
  });
  await setup(page, { runs: ['A', 'B'], manifests: { new: files, ref: { ...files, 'image.png': { st_size: 1000, md5: 'd' } } } });
  const [first, second] = [100, 101].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  await first.getByRole('button', { name: /vs ref/ }).click();
  await first.getByRole('radio', { name: 'ref', exact: true }).click();
  await first.getByRole('option', { name: /denoise/ }).click();
  // every run, with the file of its own reference run
  for (const card of [first, second]) await expect.poll(() => labelsOf(card)).toEqual(['new · image.png', 'ref stages/denoise.png']);
  await expect.poll(() => [...tiles].sort()).toEqual(['ref-A', 'ref-B']);
  // the same file of new, then all three images
  await first.getByRole('button', { name: /vs ref · stages/ }).click();
  await first.getByRole('radio', { name: 'new', exact: true }).click();
  await expect.poll(() => labelsOf(second)).toEqual(['new · image.png', 'new stages/denoise.png']);
  await first.getByRole('radio', { name: 'Next to it' }).click();
  await page.keyboard.press('Escape');
  for (const card of [first, second]) await expect.poll(async () => (await labelsOf(card)).sort()).toEqual(['new stages/denoise.png', 'new · image.png', 'ref · image.png']);
  // clicking its name compares the two others with it
  await first.getByRole('button', { name: /^new stages\/denoise\.png/ }).click();
  await expect(first.locator('.qiv-tile-note')).toHaveText([/from new · stages\/denoise\.png$/, /from new · stages\/denoise\.png$/]);
  // c: without it
  await first.locator('.qiv-pane').first().hover({ position: { x: 50, y: 50 } });
  await page.keyboard.press('c');
  for (const card of [first, second]) await expect.poll(() => labelsOf(card)).toEqual(['new', 'ref']);
});

// The picture copied last: its size, and its colors at places given as shares of its width and height
const copiedPicture = (page, places) => page.evaluate(async places => {
  const bitmap = await createImageBitmap(await window.copied_picture);
  const canvas = Object.assign(document.createElement('canvas'), { width: bitmap.width, height: bitmap.height });
  const context = canvas.getContext('2d');
  context.drawImage(bitmap, 0, 0);
  return {
    width: bitmap.width, height: bitmap.height,
    colors: places.map(([x, y]) => [...context.getImageData(Math.floor(x * bitmap.width), Math.floor(y * bitmap.height), 1, 1).data].slice(0, 3)),
  };
}, places);

test('copies any of three images, their differences, or all of them as shown', async ({ page }) => {
  // what browsers let pages read from the clipboard differs: we keep what's written
  await page.addInitScript(() => {
    window.ClipboardItem = class { constructor(items) { this.items = items; } };
    Object.defineProperty(navigator, 'clipboard', { value: { write: async ([item]) => { window.copied_picture = item.items['image/png']; await window.copied_picture; } } });
  });
  const files = { 'image.png': { st_size: 1000, md5: 'a' }, 'stages/denoise.png': { st_size: 1000, md5: 'b' } };
  await setup(page, { runs: ['A'], manifests: { new: files, ref: { ...files, 'image.png': { st_size: 1000, md5: 'd' } } } });
  const card = page.locator('.output-card[data-output-id="100"]');
  await expect.poll(() => labelsOf(card)).toEqual(['new', 'ref']);
  await card.getByRole('button', { name: /vs ref/ }).click();
  await card.getByRole('radio', { name: 'new', exact: true }).click();
  await card.getByRole('option', { name: /denoise/ }).click();
  // it closes once a file is picked
  await card.getByRole('button', { name: /vs new · stages/ }).click();
  await card.getByRole('radio', { name: 'Next to it' }).click();
  await page.keyboard.press('Escape');
  await expect(card.locator('.qiv-tile')).toHaveCount(2);
  await expect(card.locator('.qiv-tile-note')).toHaveCount(2);

  const menu = card.getByRole('group', { name: 'Copy or save the images' });
  const copy = async (role, name) => {
    await card.getByRole('button', { name: 'Copy or save the images' }).click();
    await menu.getByRole(role, { name }).click();
    await expect(menu).toHaveCount(0);
    await expect(card.locator('.qiv-toast')).toContainText('Copied the');
  };
  const near = (color, expected) => color.forEach((value, i) => expect(Math.abs(value - expected[i])).toBeLessThan(12));
  // the square of the new image is at 120, 120 (images, above)
  const square_at = [120 / size.width, 120 / size.height];
  await copy('button', /^Copy the ref.* image$/);
  near((await copiedPicture(page, [square_at])).colors[0], [60, 60, 128]);
  // the third image: the new one, inverted
  await copy('button', /^Copy the .*denoise.* image$/);
  const third = await copiedPicture(page, [square_at]);
  near(third.colors[0], [235, 235, 235]);

  // all: as large as what shows, each image in its place
  const stage = await card.locator('.qiv-stage').boundingBox();
  const places = await card.locator('.qiv-stage').evaluate((element, [x, y]) => {
    const all = element.getBoundingClientRect();
    return [element.querySelector('.qiv-pane'), ...element.querySelectorAll('.qiv-tile')].map(tile => {
      const box = tile.getBoundingClientRect();
      return [(box.left - all.left + x * box.width) / all.width, (box.top - all.top + y * box.height) / all.height];
    });
  }, square_at);
  await copy('menuitem', 'Copy all, as shown');
  const all = await copiedPicture(page, places);
  expect(Math.abs(all.width / all.height - stage.width / stage.height)).toBeLessThan(0.02);
  near(all.colors[0], [20, 20, 20]);
  near(all.colors[1], [60, 60, 128]);
  near(all.colors[2], [235, 235, 235]);

  // the differences have their own
  await card.getByRole('radio', { name: 'Difference' }).click();
  await expect(card.locator('.qiv-tile canvas.qiv-diff')).toHaveCount(2);
  await copy('button', /^Copy the difference .*ref/);
  expect((await copiedPicture(page, [square_at])).width).toBe(third.width);
  // and all of them come with the legend of their colors: the two ends of its bar
  const bar = await card.locator('.qiv-legend-bar').evaluate(element => {
    const all = element.closest('.qiv-stage').getBoundingClientRect();
    const box = element.getBoundingClientRect();
    const colors = getComputedStyle(element).backgroundImage.match(/rgb\([^)]*\)/g).map(color => color.match(/\d+/g).map(Number));
    const y = (box.top - all.top + box.height / 2) / all.height;
    return { places: [box.left + 1.5, box.right - 1.5].map(x => [(x - all.left) / all.width, y]), colors: [colors[0], colors.at(-1)] };
  });
  await copy('menuitem', 'Copy all, as shown');
  const with_legend = await copiedPicture(page, bar.places);
  with_legend.colors.forEach((color, i) => color.forEach((value, c) => expect(Math.abs(value - bar.colors[i][c])).toBeLessThan(40)));
});

test("compares with each run's input", async ({ page }) => {
  const inputs = new Set();
  page.on('request', request => {
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path.startsWith('/iiif/2/mnt/database/') && path.endsWith('/info.json')) inputs.add(path.split('/')[6]);
  });
  await setup(page, { runs: ['A', 'B'] });
  const [first, second] = [100, 101].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect.poll(() => labelsOf(second)).toEqual(['new', 'ref']);
  await first.getByRole('button', { name: /vs ref/ }).click();
  await expect(first.getByRole('option', { name: /^input/ })).toContainText("The run's input: A.png");
  await first.getByRole('option', { name: /^input/ }).click();
  await expect.poll(() => labelsOf(first)).toEqual(['new · image.png', 'input · A.png']);
  await expect.poll(() => labelsOf(second)).toEqual(['new · image.png', 'input · B.png']);
  await expect(first.locator('.qiv-toast')).toHaveText('Comparing with input in every run');
  // each run's own input, read by the image server from the inputs' folder
  await expect.poll(() => [...inputs].sort()).toEqual(['A.png', 'B.png']);
});

test('runs a blind test: shuffled, called A and B, then revealed', async ({ page }) => {
  // the test's seed: the first and third viewers show the reference first, the second doesn't
  await page.addInitScript(() => { Math.random = () => 0.25; });
  await setup(page, { runs: ['A', 'B', 'C'] });
  const cards = [100, 101, 102].map(id => page.locator(`.output-card[data-output-id="${id}"]`));
  await expect(loadedLabel(cards[1], 'new')).toBeVisible();

  // from the toolbar, or h
  await cards[0].getByRole('button', { name: 'Blind test' }).click();
  for (const card of cards.slice(0, 2)) await expect.poll(() => labelsOf(card)).toEqual(['A', 'B']);
  // nothing tells which is new: names, the values' colors, the swap button
  const pane = cards[1].locator('.qiv-pane').first();
  await pane.hover({ position: { x: 120, y: 100 } });
  const readout = cards[1].locator('.qiv-readout');
  await expect(readout).toContainText(/A image \d+/);
  await expect(readout).not.toContainText(/new|ref\b/);
  await expect(cards[0].getByRole('button', { name: /^Swap/ })).toHaveAttribute('aria-pressed', 'false');

  // swapping keeps the names with the images
  await page.keyboard.press('t');
  await expect.poll(() => labelsOf(cards[1])).toEqual(['B', 'A']);
  await page.keyboard.press('t');
  // toggling, from anywhere on the page: A everywhere, then B, then A
  await page.keyboard.press('3');
  await page.mouse.move(2, 300);
  for (const [i, expected] of [['A'], ['B'], ['A']].entries()) {
    if (i > 0) await page.keyboard.press('t');
    for (const card of cards.slice(0, 2)) await expect.poll(() => labelsOf(card)).toEqual(expected);
  }
  await page.keyboard.press('1');

  // which was which
  await cards[1].getByRole('button', { name: 'Reveal' }).click();
  await expect.poll(() => labelsOf(cards[0])).toEqual(['ref · A', 'new · B']);
  await expect.poll(() => labelsOf(cards[1])).toEqual(['new · A', 'ref · B']);
  // done: new first again
  await pane.hover({ position: { x: 120, y: 100 } });
  await page.keyboard.press('h');
  await expect.poll(() => labelsOf(cards[0])).toEqual(['new', 'ref']);
  await expect.poll(() => labelsOf(cards[1])).toEqual(['new', 'ref']);
  await expect(cards[0].getByRole('button', { name: 'Blind test' })).toBeVisible();
});

test('shows one image when the reference is the same file', async ({ page }) => {
  await setup(page, { manifests: {
    new: { 'image.png': { st_size: 1000, md5: 'same' } },
    ref: { 'image.png': { st_size: 1000, md5: 'same' } },
  } });
  await expect(page.getByText('same image as the reference')).toBeVisible();
  await expect(page.getByRole('radiogroup', { name: 'Compare' })).toHaveCount(0);
  await expect(page.locator('.qiv-readout')).toContainText('512×384');
});

test("a run's menu stays inside the window and scrolls, its submenus out of it", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 420 });
  await setup(page, { runs: ['A', 'B'], own_annotations: OWN_ANNOTATIONS });
  const inside = async locator => {
    const box = await locator.boundingBox();
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(420);
  };
  const card = page.locator('.output-card[data-output-id="100"]');
  const origin = page.getByRole('menuitem', { name: /^Batch & database in names/ });
  const opened = async () => {
    const menu = page.getByRole('menu').filter({ has: page.getByRole('menuitem', { name: /^Annotate this input/ }) });
    await inside(menu);
    expect(await menu.evaluate(e => e.scrollHeight > e.clientHeight)).toBe(true);
    // the last items are a scroll away, and what opens from them isn't cut
    await origin.scrollIntoViewIfNeeded();
    await origin.hover();
    const always = page.getByRole('option', { name: 'Always' });
    await expect(always).toBeVisible();
    await always.hover();
    await page.waitForTimeout(600);
    await expect(menu).toBeVisible();
    await inside(always);
    return always;
  };
  await card.getByRole('button', { name: 'Run actions' }).click();
  await (await opened()).click();
  await expect(page.locator('.run-origin').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(origin).toHaveCount(0);
  // the same menu, on the run's name
  await card.locator('.run-name').first().hover();
  await opened();
});
