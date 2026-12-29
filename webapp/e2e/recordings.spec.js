// The recording viewer on the commit page: robotics recordings (MCAP) in the Rerun viewer, against a mocked API.
// The recordings are tests/fixtures/recordings/ (make.py): the new run's path drifts from the reference's.
// The Rerun viewer draws with WebGL 2: headless Chromium has it with SwiftShader.
import { readFileSync } from 'node:fs';
import { test, expect } from './fixtures/test';

test.use({ launchOptions: async ({ launchOptions, browserName }, provide) => {
  const args = ['--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--ignore-gpu-blocklist'];
  await provide(browserName === 'chromium' ? { ...launchOptions, args } : launchOptions);
} });
// the viewer's WebAssembly is 75 MB: compiling it takes a while on CI's machines
test.setTimeout(120_000);

const project = 'group/repo';
const qatools_config = { outputs: { visualizations: [{ name: 'Recording', path: 'recording.mcap', time: 'end', camera: 'above' }] } };

const output = (id, hexsha) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'drives/A', test_input_metadata: {},
});
// the batches need different ids, else the runs are compared with themselves
const commit = (hexsha, batch_id, message) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha) },
  } },
});

// Longest matching prefix wins
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commit/new': commit('new', 1, 'New'),
  '/api/v1/commit/ref': commit('ref', 2, 'Reference'),
};

const recordings = {
  new: readFileSync(new URL('../../tests/fixtures/recordings/new.mcap', import.meta.url)),
  ref: readFileSync(new URL('../../tests/fixtures/recordings/reference.mcap', import.meta.url)),
};

const setup = async (page, { manifests, missing = [], texts = {} }) => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  // the runs' files
  const requested = [];
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const hexsha = pathname.split('/')[4];
    if (pathname.endsWith('/manifest.outputs.json')) return route.fulfill({ json: manifests[hexsha] ?? {} });
    if (pathname.endsWith('/recording.mcap') && recordings[hexsha] && !missing.includes(hexsha)) {
      requested.push(hexsha);
      return route.fulfill({ body: recordings[hexsha], contentType: 'application/octet-stream' });
    }
    const text = texts[hexsha]?.[pathname.split('/').at(-1)];
    return text === undefined ? route.fulfill({ status: 404, body: '' }) : route.fulfill({ body: text, contentType: 'text/plain' });
  });
  // the viewer is offline: no usage data, no update checks
  const outside = [];
  page.on('request', request => {
    const { hostname } = new URL(request.url());
    if (hostname !== 'localhost' && !request.url().startsWith('data:') && !request.url().startsWith('blob:')) outside.push(request.url());
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=visualizations`);
  return { requested, outside };
};

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors thrown in the page').toEqual([]);
});

const manifest = (recording, md5) => ({ 'recording.mcap': { st_size: recording.length, md5 } });

test('shows the new recording next to the reference, loaded and synced, offline', async ({ page }) => {
  const { requested, outside } = await setup(page, { manifests: { new: manifest(recordings.new, 'new'), ref: manifest(recordings.ref, 'ref') } });
  const viewer = page.locator('.qa-recording');
  await expect(viewer).toHaveAttribute('data-loaded', 'true', { timeout: 100_000 });
  expect(requested.sort()).toEqual(['new', 'ref']);
  // one Rerun viewer per side
  await expect(viewer.locator('.qa-recording-pane canvas')).toHaveCount(2);
  await expect(page.getByText('Identical to the reference')).toHaveCount(0);
  await expect(page.getByLabel('Download recording.mcap')).toHaveCount(2);
  // both start at the same time: there's nothing to align
  await expect(viewer.getByRole('button', { name: 'Same timestamps' })).toHaveCount(0);

  // the camera: moving one 3D view moves the other's
  await expect(viewer.getByRole('button', { name: 'Synced' })).toBeVisible();
  const cameras = () => viewer.evaluate(async root => Promise.all(['new', 'reference'].map(async side => {
    const rerun = root.rerunViewers[side];
    const view = (await rerun.getState()).views.find(v => v.class === '3D');
    const { blueprint } = await rerun.getBlueprint({ kind: 'recording' });
    return blueprint[`/view/${view.viewId}/EyeControls3D`]?.EyeControls3D?.position?.map(x => Math.round(x * 100) / 100);
  })));
  const before = (await cameras())[0];
  const drag = async index => {
    const box = await viewer.locator('.qa-recording-canvas').nth(index).boundingBox();
    const [x, y] = [box.x + box.width * 0.3, box.y + box.height / 2];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + 150, y + 40, { steps: 10 });
    await page.mouse.up();
  };
  // Rerun sees a drag that ends before it draws its next frame as a click: again, when a frame takes a second (WebKit, on the CPU)
  const dragUntil = (index, moved) => expect(async () => {
    await drag(index);
    await expect.poll(async () => moved(...(await cameras()).map(camera => JSON.stringify(camera)))).toBe(true);
  }).toPass();
  await dragUntil(0, (new_, ref) => !!new_ && new_ !== JSON.stringify(before) && new_ === ref);
  const after_new = (await cameras())[0];
  await dragUntil(1, (new_, ref) => ref !== JSON.stringify(after_new) && new_ === ref);

  // the wheel's zoom goes on for a while in the one people use: the other ends at the same place
  const before_zoom = (await cameras())[0];
  const box = await viewer.locator('.qa-recording-canvas').first().boundingBox();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
  for (let i = 0; i < 3; i++) await page.mouse.wheel(0, -120);
  let last;
  await expect.poll(async () => {
    const now = await cameras();
    const still = JSON.stringify(now) === JSON.stringify(last);
    last = now;
    return still && JSON.stringify(now[0]) !== JSON.stringify(before_zoom) && JSON.stringify(now[0]) === JSON.stringify(now[1]);
  }, { intervals: [1000], timeout: 20_000 }).toBe(true);

  // A/B: one at a time
  await viewer.getByRole('button', { name: 'A/B' }).click();
  const panes = viewer.locator('section.qa-recording-pane');
  await expect.poll(() => panes.evaluateAll(sections => sections.map(s => getComputedStyle(s).visibility))).toEqual(['visible', 'hidden']);
  await viewer.getByRole('button', { name: /^B: / }).click();
  await expect.poll(() => panes.evaluateAll(sections => sections.map(s => getComputedStyle(s).visibility))).toEqual(['hidden', 'visible']);
  expect(outside, 'requests outside the server').toEqual([]);
});

test('shows the new recording alone when the reference has none', async ({ page }) => {
  const { requested } = await setup(page, { manifests: { new: manifest(recordings.new, 'new'), ref: {} } });
  const viewer = page.locator('.qa-recording');
  await expect(viewer).toHaveAttribute('data-loaded', 'true', { timeout: 100_000 });
  expect(requested).toEqual(['new']);
  await expect(viewer.locator('.qa-recording-pane canvas')).toHaveCount(1);
  await expect(viewer.getByRole('button', { name: 'A/B' })).toHaveCount(0);
});

test('stops waiting when a recording can\'t be downloaded', async ({ page }) => {
  // the manifest lists the file, the server doesn't have it: its side says so, the other one opens
  await setup(page, { manifests: { new: manifest(recordings.new, 'new'), ref: manifest(recordings.ref, 'ref') }, missing: ['ref'] });
  const viewer = page.locator('.qa-recording');
  await expect(viewer).toHaveAttribute('data-loaded', 'true', { timeout: 100_000 });
  await expect(viewer.getByText("The server doesn't have this file anymore")).toBeVisible();
  await expect(viewer.getByRole('button', { name: 'From above' })).toBeEnabled();
});

test("doesn't open a recording too large for a browser, and offers it to other tools", async ({ page }) => {
  await setup(page, { manifests: { new: { 'recording.mcap': { st_size: 2_000_000_000, md5: 'new' } }, ref: {} }, missing: ['new'] });
  const viewer = page.locator('.qa-recording');
  await expect(viewer.getByText('This recording is too large to open here')).toBeVisible();
  await expect(viewer.getByRole('button', { name: 'Download 2.0 GB' })).toBeVisible();
  await expect(viewer.getByRole('button', { name: 'Open anyway' })).toHaveCount(0);
  await expect(viewer.locator('canvas')).toHaveCount(0);
});

test('clicking an event moves both recordings there, and the topics\' plots', async ({ page }) => {
  const event = (time, name) => JSON.stringify({ time, name, severity: 'error' });
  const texts = {
    new: {
      'recording.events.jsonl': `${event(0.5, 'collision')}\n${event(1.2, 'planner')}`,
      'recording.series.json': JSON.stringify({ format: 'qaboard-series', version: 1, started_at: 0, series: {
        speed: { points: 3, step: [0, 1, 2], time: [0, 1, 2], value: [1, 2, 3], axis: 'time', x: [0, 1, 2] },
      } }),
    },
    ref: { 'recording.events.jsonl': event(0.8, 'lidar') },
  };
  const listed = hexsha => ({ ...manifest(recordings[hexsha], hexsha), ...Object.fromEntries(Object.keys(texts[hexsha]).map(path => [path, { st_size: 1, md5: `${hexsha}-${path}` }])) });
  await setup(page, { manifests: { new: listed('new'), ref: listed('ref') }, texts });
  const viewer = page.locator('.qa-recording');
  // how long after the start of each recording they are, in seconds
  const times = () => viewer.evaluate(async root => Promise.all(['new', 'reference'].map(async side => {
    const recording = (await root.rerunViewers[side].getState()).recordings[0];
    const { timeline, time } = recording.currentTime;
    const { timeRange } = recording.timelines.find(({ name }) => name === timeline);
    return [recording.playState, Math.round((Number(time) - Number(timeRange.start)) / 1e7) / 100];
  })));
  // before they are loaded: they start there, although qaboard.yaml says at the end
  await page.getByRole('button', { name: /collision/ }).click();
  await expect(viewer).toHaveAttribute('data-loaded', 'true', { timeout: 100_000 });
  await expect.poll(times).toEqual([['paused', 0.5], ['paused', 0.5]]);
  expect(decodeURIComponent(page.url())).toContain('"moment":{"run":1,"time":0.5}');
  // the reference's own
  await page.getByRole('button', { name: /lidar/ }).click();
  await expect.poll(times).toEqual([['paused', 0.8], ['paused', 0.8]]);
  const cursor = page.getByTestId('series-viewer').locator('.shapelayer path');
  await expect(cursor).toHaveCount(1);
  const place = async () => (await cursor.boundingBox()).x;
  const before = await place();
  await page.getByRole('button', { name: /planner/ }).click();
  await expect.poll(times).toEqual([['paused', 1.2], ['paused', 1.2]]);
  await expect.poll(place).toBeGreaterThan(before);
});
