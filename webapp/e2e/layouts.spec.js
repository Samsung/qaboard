// How the runs show in Visualizations: Cards, Sheet, Tiles and Rows (src/layouts/), and how Tiles and Rows open them.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const run = (id, input, metrics, rest) => ({
  id, test_input_path: input, test_input_database: '/data', configurations: [], platform: 'linux', output_type: 'run', metrics,
  test_input_metadata: {}, is_failed: false, is_pending: false, data: {}, output_dir_url: `/s/${id}`, ...rest,
});
const commit = (id, runs) => ({
  id, hexsha: id, project_id: project, branch: 'master', committer_name: 'Alice', message: id, parents: [], data: {},
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z', latest_output_datetime: '2026-09-01T10:00:00Z',
  batches: { default: { id: `${id}1`, label: 'default', data: {}, outputs: Object.fromEntries(runs.map(r => [r.id, r])) } },
});
// 1: failed. 2 to 13: regressed, the worst first. 20, 21: better. 30 to 32: the same, folded
const regressed = Array.from({ length: 12 }, (_, i) => 2 + i);
const same = [30, 31, 32];
const name = id => `scene-${String(id).padStart(2, '0')}.png`;
const commits = {
  abc123: commit('abc123', [
    run(1, name(1), {}, { is_failed: true }),
    ...regressed.map(id => run(id, name(id), { psnr: 20 + id, runtime: 100 })),
    ...[20, 21].map(id => run(id, name(id), { psnr: 65 - id, runtime: 100 })),
    ...same.map(id => run(id, name(id), { psnr: 40, runtime: 100 })),
  ]),
  def456: commit('def456', [1, ...regressed, 20, 21, ...same].map(id => run(100 + id, name(id), { psnr: 40, runtime: 100 }))),
};
const shown = [1, ...regressed, 20, 21].map(String);
const images = { outputs: { visualizations: [{ name: 'Report', path: 'report.txt' }, { name: 'Photo', path: 'photo.png' }] } };
const metrics = {
  summary_metrics: ['psnr'], main_metrics: ['psnr', 'runtime'],
  available_metrics: { psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false }, runtime: { label: 'Runtime', suffix: ' ms', smaller_is_better: true } },
};
// a 2x2 image: the run's, and another for the reference's
const svg = color => `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"><rect width="300" height="200" fill="${color}"/></svg>`;

// files: a run's files besides its report, by default those `images` shows
const mock = async (page, { config = images, files = id => config === images ? { 'photo.png': { md5: id, st_size: 9 } } : {} } = {}) => {
  const listed = [];
  const data = { qatools_config: config, qatools_metrics: metrics };
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/iiif/**', route => route.fulfill({ body: svg(/%2F1\d\d%2F/i.test(route.request().url()) ? 'teal' : 'tomato'), contentType: 'image/svg+xml' }));
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const id = pathname.split('/')[2];
    if (!pathname.includes('manifest')) return route.fulfill({ body: 'ok' });
    listed.push(id);
    return route.fulfill({ json: { 'report.txt': { md5: 'r', st_size: 2 }, ...files(id) } });
  });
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
  return { listed };
};

const url = `/${project}/commit/abc123?reference=def456&selected_views=visualizations`;
const layouts = page => page.getByRole('radiogroup', { name: 'How the runs show' });
const items = page => page.locator('[data-runs-layout] li[data-run]');
const runs = page => items(page).evaluateAll(all => all.map(item => item.dataset.outputId));
const item = (page, id) => page.locator(`[data-runs-layout] li[data-output-id="${id}"]`);
const button = (page, id) => item(page, id).getByRole('button', { name: `Open the outputs of ${name(id)}` });
const pane = page => page.getByRole('complementary', { name: 'Run outputs' });
const opened = (page, id) => expect(pane(page).getByRole('heading', { name: name(id) })).toBeVisible();
const columns = page => page.locator('[data-runs]').nth(1).evaluate(grid => getComputedStyle(grid).gridTemplateColumns.split(' ').length);

test('people choose how the runs show, and the browser remembers', async ({ page }) => {
  await mock(page);
  await page.goto(url);
  await expect(layouts(page).getByRole('radio', { name: 'Cards' })).toBeChecked();
  await expect(page.locator('.output-card').first()).toBeVisible();
  await layouts(page).getByText('Tiles').click();
  await expect.poll(() => runs(page)).toEqual(shown);
  await expect(page.locator('.output-card')).toHaveCount(0);
  await expect(page).not.toHaveURL(/layout=/);
  await page.reload();
  await expect(layouts(page).getByRole('radio', { name: 'Tiles' })).toBeChecked();
  // the same sections, order and folding as the cards
  await expect(page.locator('.qa-runs-section-label')).toHaveText(['Failed', 'Regressed', 'Improved', 'Same metrics']);

  // a link's layout doesn't change people's
  await page.goto(`${url}&layout=rows`);
  await expect(layouts(page).getByRole('radio', { name: 'Rows' })).toBeChecked();
  await page.goto(url);
  await expect(layouts(page).getByRole('radio', { name: 'Tiles' })).toBeChecked();
});

test('the command palette does what the page can: layouts, the next regressed run, filters', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await mock(page);
  await page.goto(url);
  await expect(page.locator('.output-card').first()).toBeVisible();
  const palette = page.getByRole('dialog', { name: 'Search QA-Board' });
  const pick = async (text, title) => {
    await page.keyboard.press('Control+k');
    await expect(palette.getByRole('group', { name: 'On this page' })).toBeVisible();
    await page.keyboard.type(text);
    // a click: Enter may come before the items follow what's typed, on a busy machine
    await palette.getByRole('option', { name: title }).click();
    await expect(palette).toHaveCount(0);
  };
  await pick('tiles', 'Show the runs as tiles');
  await expect(layouts(page).getByRole('radio', { name: 'Tiles' })).toBeChecked();
  await pick('regressed', 'Next regressed run');
  await opened(page, 2);
  await pick('regressed', 'Next regressed run');
  await opened(page, 3);
  await pick('failed', 'Show only the failed runs');
  await expect.poll(() => runs(page)).toEqual(['1']);
  await pick('all the', 'Show all the runs');
  await expect.poll(() => runs(page)).toEqual(shown);
});

test('people who used the contact sheet still have it', async ({ page }) => {
  await mock(page);
  await page.addInitScript(() => localStorage.setItem('qaboard-prefs', JSON.stringify({ state: { imageContactSheet: true }, version: 1 })));
  await page.goto(url);
  await expect(layouts(page).getByRole('radio', { name: 'Sheet' })).toBeChecked();
});

test('tiles show a cover and why each run is there, and list the files of the runs on screen only', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 500 });
  const { listed } = await mock(page);
  await page.goto(`${url}&layout=tiles`);
  await expect(item(page, 2).getByTestId('run-cover')).toHaveJSProperty('naturalWidth', 300);
  await expect(item(page, 2).getByTestId('run-why')).toHaveText('Regressed: PSNR -18 dB');
  await expect(item(page, 1).getByTestId('run-why')).toHaveText('Failed');
  // its section and its metrics say it already: only screen readers hear it
  await expect(item(page, 2).getByTestId('run-why').locator('> :not(.qa-sr-only)')).toHaveCount(0);
  await expect(item(page, 2).getByTestId('run-metrics')).toHaveText(/PSNR\s*22 dB\s*-45%\s*Runtime\s*100 ms\s*=/);
  // the folded runs' files, and those of the references, wait for people to want them
  expect(listed.filter(id => same.includes(+id) || +id > 100)).toEqual([]);
  // the image of the reference, in place
  await item(page, 2).hover();
  const flip = item(page, 2).getByTestId('cover-reference');
  await expect(flip).toBeVisible();
  expect(listed.filter(id => +id > 100)).toEqual(['102']);
  await flip.hover();
  await expect(flip).toHaveAttribute('data-shown', 'true');
});

test('a run that did not change has its values on a quiet line, not a verdict', async ({ page }) => {
  await mock(page);
  await page.goto(`${url}&layout=tiles&group_by=none`);
  const metrics_of = id => item(page, id).getByTestId('run-metrics');
  await expect(metrics_of(30)).toHaveText(/^PSNR 40 dB\s*Runtime 100 ms$/);
  expect(await metrics_of(30).evaluate(element => element.tagName)).toBe('SPAN');
  expect(await metrics_of(2).evaluate(element => element.tagName)).toBe('DL');
});

test("the sheet shows each run's images next to its metrics, and its other visualizations on demand", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await mock(page);
  await page.route('**/report.txt*', route => route.fulfill({ body: 'the report' }));
  await page.goto(`${url}&layout=sheet`);
  const strip = page.locator('[data-output-id="2"].output-card, [data-output-id="2"] .output-card').first();
  const viewer = strip.locator('.qiv').first();
  await expect(viewer).toBeVisible();
  const facts = await strip.getByTestId('run-metrics').boundingBox();
  const image = await viewer.boundingBox();
  expect(image.x).toBeGreaterThan(facts.x + facts.width);
  // several runs per screen
  expect((await strip.boundingBox()).height).toBeLessThan(400);
  const report = strip.locator('[data-viewer]').filter({ hasText: 'the report' });
  await expect(report).toHaveCount(0);
  await strip.getByTestId('strip-rest').click();
  await expect(report.first()).toBeVisible();
  await strip.getByTestId('strip-rest').click();
  await expect(report).toHaveCount(0);
});

// A viewer that needs a lot of room, or cards of a fixed width, scroll in their card: the page never scrolls sideways,
// and the buttons above the runs stay on the screen, also once the window got narrower
for (const [what, width, content] of [
  ['a wide report', undefined, '<div style="width: 2400px; height: 60px; background: teal">wide</div>'],
  ['a plot, in cards wider than the window', '1180px', undefined],
])
  test(`the page is never wider than the window: ${what}`, async ({ page }) => {
    await page.setViewportSize({ width: 1600, height: 900 });
    const figure = { data: [{ x: [1, 2, 3], y: [1, 4, 9] }], layout: { title: { text: 'Curve' } } };
    const path = content ? 'report.html' : 'curve.plotly.json';
    await mock(page, {
      config: { outputs: { ...(width && { style: { width } }), visualizations: [{ name: 'Wide', path }] } },
      files: id => ({ [path]: { md5: `w${id}`, st_size: 99 } }),
    });
    await page.route(`**/${path}*`, route => content ? route.fulfill({ body: content, contentType: 'text/html' }) : route.fulfill({ json: figure }));
    await page.goto(`${url}&layout=cards`);
    const card = page.locator('[data-output-id="2"]').first();
    await expect(content ? card.locator('iframe').first() : card.locator('.js-plotly-plot').first()).toBeVisible();
    const last_button = page.getByRole('button', { name: 'Script' });
    for (const size of [1600, 1100, 900]) {
      await page.setViewportSize({ width: size, height: 900 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(size);
      await expect(last_button).toBeInViewport({ ratio: 1 });
      await expect.poll(() => card.evaluate(element => element.getBoundingClientRect().right)).toBeLessThanOrEqual(size);
    }
  });

test('holding Space on a tile shows the image of the reference', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 900 });
  await mock(page);
  await page.goto(url);
  // the radio people click keeps the focus: Space is still the tile's
  await layouts(page).getByText('Tiles').click();
  await expect(item(page, 2).getByTestId('run-cover')).toHaveJSProperty('naturalWidth', 300);
  const shows_reference = id => item(page, id).locator('[data-testid="cover-reference"][data-shown]');
  const top = await page.evaluate(() => window.scrollY);
  await item(page, 2).hover({ position: { x: 60, y: 100 } });
  await page.keyboard.down('Space');
  await expect(shows_reference(2)).toBeVisible();
  // it follows the pointer
  await item(page, 3).hover({ position: { x: 60, y: 100 } });
  await expect(shows_reference(3)).toBeVisible();
  await expect(shows_reference(2)).toHaveCount(0);
  await page.keyboard.up('Space');
  await expect(shows_reference(3)).toHaveCount(0);
  await expect(pane(page)).toHaveCount(0);
  expect(await page.evaluate(() => window.scrollY)).toBe(top);

  // with the keyboard: on the tile with the focus, where a short press opens the run
  await button(page, 1).focus();
  await page.keyboard.press('ArrowDown');
  await expect(button(page, 2)).toBeFocused();
  await page.keyboard.down('Space');
  await expect(shows_reference(2)).toBeVisible();
  await page.waitForTimeout(300);
  await page.keyboard.up('Space');
  await expect(shows_reference(2)).toHaveCount(0);
  await expect(pane(page)).toHaveCount(0);
  await page.keyboard.press('Space');
  await opened(page, 2);
});

test('tiles show the same image for every run: not the input, that never changes', async ({ page }) => {
  await mock(page, {
    config: { outputs: { visualizations: [{ name: 'Photo', path: 'photo.png' }, { name: 'Contours', path: 'contours.png' }] } },
    files: id => ({ 'photo.png': { md5: 'photo', st_size: 9 }, ...(id === '3' ? {} : { 'contours.png': { md5: id, st_size: 9 } }) }),
  });
  await page.goto(`${url}&layout=tiles`);
  await expect(item(page, 2).getByTestId('run-cover')).toHaveAttribute('src', /contours\.png/);
  await expect(item(page, 4).getByTestId('run-cover')).toHaveAttribute('src', /contours\.png/);
  // a run without it: the best it has
  await expect(item(page, 3).getByTestId('run-cover')).toHaveAttribute('src', /photo\.png/);
  // hiding a visualization in the View options goes to the next one
  await page.goto(`${url}&layout=tiles&controls=${encodeURIComponent(JSON.stringify({ show: { Contours: false } }))}`);
  await expect(item(page, 2).getByTestId('run-cover')).toHaveAttribute('src', /photo\.png/);
});

test('a tile opens its run next to the grid, and stays where it is', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await mock(page);
  await page.goto(`${url}&layout=tiles`);
  await expect(item(page, 9)).toBeVisible();
  const before = await item(page, 9).boundingBox();
  await item(page, 9).click();
  await opened(page, 9);
  await expect(page).toHaveURL(/[?&]run=9/);
  await expect.poll(async () => Math.abs((await item(page, 9).boundingBox()).y - before.y)).toBeLessThan(3);
  const box = await item(page, 9).boundingBox();
  expect(box.x + box.width).toBeLessThan((await pane(page).boundingBox()).x);
  await page.keyboard.press('ArrowDown');
  await opened(page, 10);
  await page.keyboard.press('k');
  await opened(page, 9);
  await page.keyboard.press('Escape');
  await expect(pane(page)).toHaveCount(0);
  await expect(button(page, 9)).toBeFocused();
});

test('a tile grows into the pane and back, not from run to run, nor with reduced motion', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.addInitScript(() => {
    window.transitions = 0;
    const start = document.startViewTransition.bind(document);
    document.startViewTransition = update => { window.transitions += 1; return start(update); };
  });
  const transitions = () => page.evaluate(() => window.transitions);
  await mock(page);
  await page.goto(`${url}&layout=tiles`);
  await item(page, 4).click();
  await opened(page, 4);
  expect(await transitions()).toBe(1);
  await page.keyboard.press('ArrowDown');
  await opened(page, 5);
  expect(await transitions()).toBe(1);
  await page.keyboard.press('Escape');
  await expect(pane(page)).toHaveCount(0);
  await expect(button(page, 5)).toBeFocused();
  expect(await transitions()).toBe(2);
  await expect(page.locator('html[data-run-transition]')).toHaveCount(0);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await item(page, 4).click();
  await opened(page, 4);
  expect(await transitions()).toBe(2);
});

test('arrows go through the grid in two dimensions, and Enter opens', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 900 });
  await mock(page);
  await page.goto(`${url}&layout=tiles`);
  await expect(item(page, 2)).toBeVisible();
  const across = await columns(page);
  expect(across).toBeGreaterThan(2);
  await button(page, 1).focus();
  await page.keyboard.press('ArrowDown');
  await expect(button(page, 2)).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(button(page, 3)).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(button(page, 3 + across)).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(button(page, 3)).toBeFocused();
  await page.keyboard.press('Enter');
  await opened(page, 3);
});

test('rows say what changed, with the main metrics, and open like the tables', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await mock(page);
  await page.goto(`${url}&layout=rows`);
  await expect.poll(() => runs(page)).toEqual(shown);
  await expect(item(page, 2)).toContainText('22 dB');
  await expect(item(page, 2)).toContainText('-45%');
  await expect(page.locator('[data-metrics-header]')).toHaveText('PSNRRuntime');
  // on the run's name: nothing opens over the list
  const before = await item(page, 5).boundingBox();
  await item(page, 5).getByText(name(5)).click();
  await opened(page, 5);
  expect(Math.abs((await item(page, 5).boundingBox()).y - before.y)).toBeLessThan(3);
  await page.keyboard.press('ArrowDown');
  await opened(page, 6);
  await page.keyboard.press('Escape');
  await expect(pane(page)).toHaveCount(0);
  await expect(button(page, 6)).toBeFocused();
});

test("a click on a metric's name above the rows sorts by it, another the other way", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await mock(page);
  await page.goto(`${url}&layout=rows&group_by=none`);
  const header = page.locator('[data-metrics-header]').first();
  await expect.poll(async () => (await runs(page))[0]).toBe('1');
  await header.getByRole('button', { name: /PSNR/ }).click();
  await expect(page).toHaveURL(/sort_by=psnr/);
  await expect.poll(async () => (await runs(page)).slice(0, 2)).toEqual(['2', '3']);
  await header.getByRole('button', { name: /PSNR/ }).click();
  await expect.poll(async () => (await runs(page)).slice(0, 2)).toEqual(['20', '21']);
});

for (const layout of ['tiles', 'rows'])
  test(`${layout}: j and k go from run to run, Shift+j between sections, and folded runs wait`, async ({ page }) => {
    await page.setViewportSize({ width: 1500, height: 900 });
    await mock(page);
    await page.goto(`${url}&layout=${layout}`);
    await expect.poll(() => runs(page)).toEqual(shown);
    await page.keyboard.press('j');
    await expect(button(page, 1)).toBeFocused();
    await page.keyboard.press('j');
    await expect(button(page, 2)).toBeFocused();
    await page.keyboard.press('Shift+J');
    await expect(page.getByRole('button', { name: /^Improved/ })).toBeFocused();
    await page.keyboard.press('j');
    await expect(button(page, 20)).toBeFocused();
    await page.keyboard.press('Shift+J');
    await expect(page.getByRole('button', { name: /^Same metrics/ })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(item(page, 30)).toBeVisible();
    await page.keyboard.press('j');
    await expect(button(page, 30)).toBeFocused();
    // the pane steps from there
    await page.keyboard.press('Enter');
    await opened(page, 30);
    await page.keyboard.press('j');
    await opened(page, 31);
  });

test('a link to a run of a folded section unfolds it, with the run in view and open', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 500 });
  await mock(page);
  await page.goto(`${url}&layout=rows&run=31`);
  await opened(page, 31);
  await expect(item(page, 31)).toBeInViewport();
  // its card, for people who want all the viewers in the page
  await pane(page).getByRole('link', { name: 'Show its card' }).click();
  await expect(page).toHaveURL(/run=31/);
  await expect(page.locator('.output-card[data-output-id="31"]')).toBeInViewport();
});

test('a link to a run far down the tiles shows its whole tile', async ({ page }) => {
  // large tiles: the browser guesses a smaller height for those that aren't on the screen
  await page.setViewportSize({ width: 1360, height: 700 });
  await mock(page);
  await page.goto(`${url}&layout=tiles&run=21`);
  await opened(page, 21);
  await expect(item(page, 21)).toBeInViewport({ ratio: 1 });
});

test('projects without images have tiles with metrics and no contact sheet; other views have no layouts', async ({ page }) => {
  await mock(page, { config: { outputs: { visualizations: [{ name: 'Report', path: 'report.txt' }] } } });
  await page.goto(`${url}&layout=tiles`);
  await expect(item(page, 2)).toContainText('22 dB');
  await expect(layouts(page).getByRole('radio')).toHaveCount(3);
  await expect(layouts(page).getByRole('radio', { name: 'Sheet' })).toHaveCount(0);
  await page.goto(url.replace('visualizations', 'bit_accuracy'));
  await expect(page.locator('.output-card').first()).toBeVisible();
  await expect(layouts(page)).toHaveCount(0);
});

test('on phones, tiles are two by two and rows take two lines: nothing overflows', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mock(page);
  for (const layout of ['tiles', 'rows']) {
    await page.goto(`${url}&layout=${layout}`);
    await expect(item(page, 2)).toBeVisible();
    if (layout === 'tiles') expect(await columns(page)).toBe(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  }
});

test("people order the visualizations in the View options: the cards follow, also after a reload", async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.addInitScript(() => localStorage.setItem('controls-panel-expanded', 'true'));
  await mock(page, {
    config: { outputs: { visualizations: ['Photo', 'Contours', 'Mask'].map(name => ({ name, path: `${name}.png` })) } },
    files: id => Object.fromEntries(['Photo', 'Contours', 'Mask'].map(name => [`${name}.png`, { md5: `${name}${id}`, st_size: 9 }])),
  });
  await page.goto(`${url}&layout=cards`);
  const list = page.getByRole('list', { name: 'Visualizations, in the order of the cards' });
  const row = name => list.getByRole('listitem').filter({ hasText: name });
  // the viewers of a run's card, from top to bottom: their id starts with their place in qaboard.yaml
  const views = page.locator('[data-output-id="2"] .output-card-views > div[id]');
  const shown = () => views.evaluateAll(viewers => viewers.map(({ id }) => ['Photo', 'Contours', 'Mask'][parseInt(id)]));
  await expect.poll(shown).toEqual(['Photo', 'Contours', 'Mask']);
  await row('Mask').getByRole('button', { name: 'Move Mask' }).dragTo(row('Photo'));
  await expect(list.getByRole('listitem')).toHaveText(['Mask', 'Photo', 'Contours']);
  await expect.poll(shown).toEqual(['Mask', 'Photo', 'Contours']);
  // with the keyboard, the handle keeps the focus: press again to go on
  const handle = list.getByRole('button', { name: 'Move Mask' });
  await handle.focus();
  await page.keyboard.press('ArrowDown');
  await expect(handle).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(handle).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(list.getByRole('listitem')).toHaveText(['Photo', 'Mask', 'Contours']);
  await page.reload();
  await expect.poll(shown).toEqual(['Photo', 'Mask', 'Contours']);
  await page.getByRole('button', { name: 'Default order' }).click();
  await expect.poll(shown).toEqual(['Photo', 'Contours', 'Mask']);
});
