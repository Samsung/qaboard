// Performance benchmark: the point cloud viewer with millions of points (the new run's, the reference's and a
// ground truth, binary PCD files).
//   npm run build && BENCH_POINTS=2000000 npm run bench -- pointcloud
// Measures: from the page's load to the clouds drawn, the main thread's longest task meanwhile (the files are read
// in a Web Worker), the distances to the ground truth, and the time per frame while orbiting.
// In headless Chromium, WebGL is drawn by the CPU (SwiftShader): frames are much slower than on a GPU.
import { createServer } from 'node:http';
import { performance } from 'node:perf_hooks';
import { test } from '@playwright/test';
import { make_api, project } from './fixtures';

const nb_points = Number(process.env.BENCH_POINTS ?? 2_000_000);
const api = make_api({ nb_outputs: 1, nb_commits: 2 });
const config = { outputs: { visualizations: [{ name: 'Map', path: 'map.pcd', path_groundtruth: 'map.truth.pcd' }] } };
for (const key of Object.keys(api).filter(key => key.startsWith('/api/v1/commit/'))) api[key].data.qatools_config = config;
api['/api/v1/project'] = { ...api['/api/v1/project'], qatools_config: config };
const api_keys = Object.keys(api).sort((a, b) => b.length - a.length);

// a lidar-like map: points on a ground and on walls around, x y z intensity
const make_pcd = (seed, offset) => {
  let state = seed;
  const random = () => (state = (state * 16807) % 2147483647) / 2147483647;
  const header = Buffer.from(['VERSION 0.7', 'FIELDS x y z intensity', 'SIZE 4 4 4 4', 'TYPE F F F F', 'COUNT 1 1 1 1',
    `WIDTH ${nb_points}`, 'HEIGHT 1', 'VIEWPOINT 0 0 0 1 0 0 0', `POINTS ${nb_points}`, 'DATA binary', ''].join('\n'));
  const body = Buffer.alloc(16 * nb_points);
  for (let i = 0; i < nb_points; i++) {
    const angle = random() * 2 * Math.PI;
    const wall = random() < 0.4;
    const r = wall ? 50 + random() * 0.2 : random() * 50;
    body.writeFloatLE(Math.cos(angle) * r + offset, 16 * i);
    body.writeFloatLE(Math.sin(angle) * r, 16 * i + 4);
    body.writeFloatLE(wall ? random() * 5 : random() * 0.05, 16 * i + 8);
    body.writeFloatLE(random(), 16 * i + 12);
  }
  return Buffer.concat([header, body]);
};
const files = { new: make_pcd(1, 0.05), reference: make_pcd(2, 0), truth: make_pcd(3, 0) };

// Playwright can't fulfill requests with tens of MB: the files come from a server of ours
const server = createServer((request, response) => {
  const file = files[new URL(request.url, 'http://localhost').searchParams.get('file')];
  response.writeHead(file ? 200 : 404, { 'Content-Type': 'application/octet-stream' });
  response.end(file);
});
test.beforeAll(() => new Promise(resolve => server.listen(0, '127.0.0.1', resolve)));
test.afterAll(() => new Promise(resolve => server.close(resolve)));
const file_url = file => `http://127.0.0.1:${server.address().port}/?file=${file}`;

const setup = async page => {
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = api_keys.find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  // output ids are `${seed}0`: 10 for the new commit, 20 for the reference
  await page.route('**/s/outputs/**', route => {
    const { pathname } = new URL(route.request().url());
    const is_reference = pathname.startsWith('/s/outputs/20/');
    if (pathname.endsWith('/manifest.outputs.json'))
      return route.fulfill({ json: { 'map.pcd': { st_size: files.new.length, md5: is_reference ? 'ref' : 'new' }, 'map.truth.pcd': { st_size: files.truth.length, md5: 'truth' } } });
    if (pathname.endsWith('/map.truth.pcd')) return route.continue({ url: file_url('truth') });
    if (pathname.endsWith('/map.pcd')) return route.continue({ url: file_url(is_reference ? 'reference' : 'new') });
    return route.fulfill({ status: 404, body: '' });
  });
  await page.addInitScript(() => {
    localStorage.setItem('qaboard.release-notes.last-seen', '2999-01-01');
    window.__longest_task = 0;
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) window.__longest_task = Math.max(window.__longest_task, entry.duration);
    }).observe({ type: 'longtask', buffered: true });
  });
};

test(`point clouds: 3 x ${nb_points.toLocaleString('en-US')} points`, async ({ page }) => {
  test.setTimeout(600_000);
  await setup(page);
  const start = performance.now();
  await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=visualizations`);
  const viewer = page.locator('.pointcloud-viewer[data-state="ready"]');
  await viewer.waitFor({ timeout: 300_000 });
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const loaded = performance.now() - start;
  const longest_task = await page.evaluate(() => window.__longest_task);

  const distances_start = performance.now();
  await page.getByLabel('Color the points by').selectOption('groundtruth');
  await page.locator('.pointcloud-distance-stats').nth(1).waitFor({ timeout: 300_000 });
  const distances = performance.now() - distances_start;

  // orbit: drag across the view, and count the frames drawn
  const canvas = page.getByLabel('Point clouds, in 3D');
  const box = await canvas.boundingBox();
  const frames = await page.evaluate(() => {
    window.__frames = [];
    const loop = t => { window.__frames.push(t); if (window.__frames.length < 1e5) window.__raf = requestAnimationFrame(loop); };
    window.__raf = requestAnimationFrame(loop);
  }).then(async () => {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    for (let i = 0; i < 30; i++) await page.mouse.move(box.x + box.width / 2 + i * 8, box.y + box.height / 2 + i * 2);
    await page.mouse.up();
    return page.evaluate(() => {
      cancelAnimationFrame(window.__raf);
      const t = window.__frames;
      const gaps = t.slice(1).map((v, i) => v - t[i]).sort((a, b) => a - b);
      return { count: t.length, median: gaps[Math.floor(gaps.length / 2)], p95: gaps[Math.floor(gaps.length * 0.95)] };
    });
  });

  const counts = await page.locator('.pointcloud-viewer label').allTextContents();
  console.log(JSON.stringify({
    points_per_cloud: nb_points,
    shown: counts.map(text => text.trim()),
    load_to_drawn_ms: Math.round(loaded),
    longest_main_thread_task_ms: Math.round(longest_task),
    distances_ms: Math.round(distances),
    orbit_frame_ms: { median: Math.round(frames.median), p95: Math.round(frames.p95), frames: frames.count },
  }, null, 2));
});
