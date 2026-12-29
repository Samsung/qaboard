// Plotly figures in the run cards zoom and pan together: the new run's with the reference's, and the same file's in
// the other cards. The zoom survives redraws. Against a mocked API and storage.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const file = 'latency.plotly.json';

// a latency curve: the new run's a bit slower than the reference's. `points`: more while a run is running
const figure = (hexsha, run, points = 100) => ({
  data: [{ type: 'scatter', mode: 'lines', name: 'p99', x: Array.from({ length: points }, (_, i) => i), y: Array.from({ length: points }, (_, i) => (hexsha === 'new' ? 1.2 : 1) * (run === 'B' ? 2 : 1) * Math.sqrt(i)) }],
  layout: { title: { text: 'Latency' }, height: 300 },
});
// a 3D scatter and a table: they draw, and don't break the others
const scene = { data: [{ type: 'scatter3d', mode: 'markers', x: [1, 2, 3], y: [3, 1, 2], z: [2, 3, 1] }], layout: { height: 300 } };
const table = { data: [{ type: 'table', header: { values: ['metric', 'value'] }, cells: { values: [['p50', 'p99'], [1, 2]] } }], layout: { height: 300 } };

const output = (id, hexsha, run, is_running) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: is_running, is_running, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}-${run}/output`,
  test_input_database: '/mnt/database', test_input_path: `requests/${run}.json`, test_input_metadata: {},
});
const commit = (hexsha, batch_id, message, qatools_config, is_running) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 2, pending_outputs: 0, running_outputs: is_running ? 2 : 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: Object.fromEntries(['A', 'B'].map((run, i) => [batch_id * 100 + i, output(batch_id * 100 + i, hexsha, run, is_running)])),
  } },
});

// side_by_side: null lets the web app choose: on the same axes, for curves. extra: 3D and table figures too.
// is_running: the new commit's runs are running, and their figure has more points each time it's asked
const setup = async (page, { side_by_side = true, extra = false, is_running = false } = {}) => {
  const visualizations = [
    { name: 'Latency', path: file, ...(side_by_side === null ? {} : { side_by_side }) },
    ...(extra ? [{ name: 'Scene', path: 'scene.plotly.json' }, { name: 'Table', path: 'table.plotly.json' }] : []),
  ];
  const qatools_config = { outputs: { visualizations } };
  const manifest = hexsha => Object.fromEntries([file, 'scene.plotly.json', 'table.plotly.json'].map(f => [f, { st_size: 1000, md5: `${hexsha}-${f}` }]));
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
    '/api/v1/commit/new': commit('new', 1, 'New', qatools_config, is_running),
    '/api/v1/commit/ref': commit('ref', 2, 'Reference', qatools_config, false),
    // running runs' files are listed by the server
    '/api/v1/output/100/manifest': manifest('new'),
    '/api/v1/output/101/manifest': manifest('new'),
  };
  const fetches = { count: 0 };
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const [hexsha, run] = pathname.split('/')[4].split('-');
    if (pathname.endsWith('/manifest.outputs.json')) return route.fulfill({ json: manifest(hexsha) });
    if (pathname.endsWith(`/${file}`)) {
      if (hexsha === 'new') fetches.count += 1;
      return route.fulfill({ json: figure(hexsha, run, is_running && hexsha === 'new' ? 100 + 10 * fetches.count : 100) });
    }
    if (pathname.endsWith('/scene.plotly.json')) return route.fulfill({ json: scene });
    if (pathname.endsWith('/table.plotly.json')) return route.fulfill({ json: table });
    return route.fulfill({ status: 404 });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=output-list`);
  return fetches;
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

// Plotly (1.4 MB gzipped) loads with the first figure, then draws one figure at a time: slow on a busy machine
const loading = { timeout: 15_000 };

const card = (page, id) => page.locator(`.output-card[data-output-id="${id}"]`);
// the figures of the latency file in a card: the new run's, then the reference's
const latency = (page, id) => card(page, id).locator('.js-plotly-plot').filter({ has: page.locator('.gtitle', { hasText: 'Latency' }) });
const xrange = plot => plot.evaluate(gd => gd._fullLayout.xaxis.autorange ? 'auto' : gd._fullLayout.xaxis.range.map(v => Math.round(v)));

// Drags a zoom box over the middle of the plot, horizontally: x zooms on about 25% to 50% of its range
const zoom = async (page, plot) => {
  // it may be out of the screen: browsers scroll to the card below more or less far
  await plot.locator('.nsewdrag').first().scrollIntoViewIfNeeded();
  const box = await plot.locator('.nsewdrag').first().boundingBox();
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height * 0.5);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.52, { steps: 5 });
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.52, { steps: 5 });
  await page.mouse.up();
};
const doubleClick = async plot => {
  await plot.locator('.nsewdrag').first().dblclick({ position: { x: 50, y: 50 } });
};

test("zooming a figure zooms its reference's, and the same file's in the other cards; a double-click resets them all", async ({ page }) => {
  await setup(page);
  await expect(latency(page, 100)).toHaveCount(2, loading);
  // cards show their files when they're on screen
  await card(page, 101).scrollIntoViewIfNeeded();
  await expect(latency(page, 101)).toHaveCount(2, loading);
  const plots = [latency(page, 100).nth(0), latency(page, 100).nth(1), latency(page, 101).nth(0), latency(page, 101).nth(1)];
  for (const plot of plots) await expect.poll(() => xrange(plot)).toBe('auto');

  await zoom(page, plots[0]);
  await expect.poll(() => xrange(plots[0])).not.toBe('auto');
  const zoomed = await xrange(plots[0]);
  for (const plot of plots.slice(1)) await expect.poll(() => xrange(plot)).toEqual(zoomed);

  // from the reference's figure of the other card
  await doubleClick(plots[3]);
  for (const plot of plots) await expect.poll(() => xrange(plot)).toBe('auto');
});

test("the zoom survives redraws: the theme, a running run's new results", async ({ page }) => {
  const fetches = await setup(page, { is_running: true });
  const [new_, ref] = [latency(page, 100).nth(0), latency(page, 100).nth(1)];
  await expect(ref).toBeVisible(loading);
  const points = () => new_.evaluate(gd => gd.data[0].x.length);
  const before = await points();

  await zoom(page, new_);
  const zoomed = await xrange(new_);
  await expect.poll(() => xrange(ref)).toEqual(zoomed);

  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('html.bp6-dark')).toHaveCount(1);
  await expect.poll(() => new_.evaluate(gd => gd._fullLayout.paper_bgcolor)).toBe('rgba(0,0,0,0)');
  expect(await xrange(new_)).toEqual(zoomed);
  expect(await xrange(ref)).toEqual(zoomed);

  // the running run's figure is asked again (here when the browser is back online): it has more points
  const fetched = fetches.count;
  await page.context().setOffline(true);
  await page.context().setOffline(false);
  await expect.poll(() => fetches.count).toBeGreaterThan(fetched);
  await expect.poll(points).toBeGreaterThan(before);
  expect(await xrange(new_)).toEqual(zoomed);
  expect(await xrange(ref)).toEqual(zoomed);
});

test("unlinked from the other cards, a figure still zooms with its reference's", async ({ page }) => {
  await setup(page);
  const [new_a, ref_a, new_b] = [latency(page, 100).nth(0), latency(page, 100).nth(1), latency(page, 101).nth(0)];
  await card(page, 101).scrollIntoViewIfNeeded();
  await expect(new_b).toBeVisible(loading);
  await new_a.hover();
  await new_a.locator('.modebar-btn[data-title^="Zooms with this file\'s plots in the other cards"]').click();
  // the choice is for all the figures
  await expect(new_b.locator('.modebar-btn[data-title^="Zooms on its own"]')).toHaveCount(1);

  await zoom(page, new_a);
  const zoomed = await xrange(new_a);
  await expect.poll(() => xrange(ref_a)).toEqual(zoomed);
  expect(await xrange(new_b)).toBe('auto');
});

test("overlaid on the reference's, the figures of a file zoom together across cards; 3D figures and tables draw too", async ({ page }) => {
  await setup(page, { side_by_side: false, extra: true });
  const [a, b] = [latency(page, 100), latency(page, 101)];
  // the reference's curve and the new one's
  await expect(a.locator('.scatterlayer .trace')).toHaveCount(2, loading);
  await zoom(page, a);
  const zoomed = await xrange(a);
  expect(zoomed).not.toBe('auto');
  // cards show their files when they're on screen: the other card's figure starts zoomed like the others
  await card(page, 101).scrollIntoViewIfNeeded();
  await expect(b).toHaveCount(1, loading);
  await expect.poll(() => xrange(b)).toEqual(zoomed);

  const first = card(page, 100);
  await expect(first.locator('.js-plotly-plot .gl-container canvas').first()).toBeAttached();
  await expect(first.locator('.js-plotly-plot .table .cell-text', { hasText: 'p50' }).first()).toBeAttached();
  await doubleClick(a);
  await expect.poll(() => xrange(a)).toBe('auto');
  // figures off-screen catch up when they show
  await b.scrollIntoViewIfNeeded();
  await expect.poll(() => xrange(b)).toBe('auto');
});

test("on the same axes, the reference's curve is dashed; people's choice of side by side is remembered, with what to save in qaboard.yaml", async ({ page }) => {
  await setup(page, { side_by_side: null });
  const plots = latency(page, 100);
  await expect(plots).toHaveCount(1, loading);
  const dashes = () => plots.first().evaluate(gd => gd._fullData.map(trace => trace.line.dash));
  await expect.poll(dashes).toEqual(['dash', 'solid']);

  await card(page, 100).getByRole('radio', { name: 'Side by side' }).click();
  await expect(plots).toHaveCount(2);
  await card(page, 100).getByRole('button', { name: 'Save for everyone' }).click();
  await expect(page.getByText('side_by_side: true')).toBeVisible();
  await page.keyboard.press('Escape');

  // the values under the pointer show in both figures
  const point = await plots.first().evaluate(gd => {
    const { left, top } = gd.getBoundingClientRect();
    const { xaxis, yaxis } = gd._fullLayout;
    return { x: left + xaxis._offset + xaxis.l2p(50), y: top + yaxis._offset + yaxis.l2p(gd.data[0].y[50]) };
  });
  await page.mouse.move(point.x - 5, point.y);
  await page.mouse.move(point.x, point.y, { steps: 3 });
  await expect(plots.nth(0).locator('.hoverlayer .hovertext')).toHaveCount(1);
  await expect(plots.nth(1).locator('.hoverlayer .hovertext')).toHaveCount(1);

  await page.reload();
  await expect(plots).toHaveCount(2, loading);
  await card(page, 100).getByRole('radio', { name: 'Overlay' }).click();
  await expect(plots).toHaveCount(1);
  await expect(card(page, 100).getByRole('button', { name: 'Save for everyone' })).toHaveCount(0);
});
