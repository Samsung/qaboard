// Several references are shown together: the image viewer shows the new image and every reference stacked, each in
// its tile in the order of the header's rows, compared with the reference selected (the baseline). Against a mocked API and IIIF image server.
import { test, expect } from '@playwright/test';

import { info, tile } from './fixtures/iiif';

const project = 'group/repo';
const qatools_config = { outputs: { visualizations: [{ name: 'Output', path: 'image.png' }] } };

// A gradient: "new" has a dark square, "old" is brighter, "alt" is the same file as "ref"
const size = { width: 512, height: 384 };
const gradient = (x, y) => [x >> 1, y >> 1, 128];
const images = {
  new: { ...size, pixel: (x, y) => x >= 100 && x < 140 && y >= 100 && y < 140 ? [20, 20, 20] : gradient(x, y) },
  ref: { ...size, pixel: gradient },
  old: { ...size, pixel: (x, y) => gradient(x, y).map(v => Math.min(255, v + 30)) },
  alt: { ...size, pixel: gradient },
};
const data_hash = { new: 'new', ref: 'ref', old: 'old', alt: 'ref' };
const runs = ['A', 'B'];
// "alt" ran another configuration, and "old" has no run B
const psnr = { new: 32.6, ref: 31.4, old: 30.6, alt: 31.7 };
const output = (id, hexsha, run) => ({
  id, platform: 'linux', configurations: [hexsha === 'alt' ? 'awb-v2' : 'base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false, created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}-${run}/output`,
  test_input_database: '/mnt/database', test_input_path: `images/${run}.png`, test_input_metadata: {},
});
// without a branch: references are called by their id
const commit = (hexsha, batch_id, message) => ({
  id: hexsha, hexsha, project_id: project, branch: '', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false, data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: runs.length, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: Object.fromEntries(runs.map((run, i) => [batch_id * 100 + i, output(batch_id * 100 + i, hexsha, run)])),
  } },
});
const commits = { new: commit('new', 1, 'New'), ref: commit('ref', 2, 'Reference'), old: commit('old', 3, 'Older'), alt: commit('alt', 4, 'Alternative') };
const hexshaOf = folder => folder.split('-')[0];

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 4 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
  };
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    const id = url.pathname.match(/^\/api\/v1\/commit\/(\w+)$/)?.[1];
    if (id && commits[id]) {
      // with its runs, the older reference takes a while: its tiles wait for it
      if (id === 'old' && !url.searchParams.has('summary') && !/outputs=(false|0)/.test(url.search)) await new Promise(resolve => setTimeout(resolve, 2000));
      return route.fulfill({ json: commits[id] });
    }
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => url.pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const hexsha = hexshaOf(pathname.split('/')[4]);
    if (pathname.endsWith('/manifest.outputs.json'))
      return route.fulfill({ json: {
        'image.png': { st_size: 1000, md5: hexsha, md5_data: data_hash[hexsha] },
        'stages/denoise.png': { st_size: 1000, md5: `${hexsha}-denoise`, md5_data: `${hexsha}-denoise` },
      } });
    return route.fulfill({ status: 404 });
  });
  await page.route('**/iiif/2/**', route => {
    const { pathname } = new URL(route.request().url());
    const [identifier, ...request] = pathname.replace(/^\/iiif\/2\//, '').split('/');
    const [, , folder] = decodeURIComponent(identifier).split('/');
    // the runs' inputs (test_input_database): any image
    const image = images[hexshaOf(folder)] ?? images.new;
    if (request.join('/') === 'info.json') return route.fulfill({ json: info(identifier, image) });
    return route.fulfill({ body: tile(request.join('/'), image), contentType: 'image/png' });
  });
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

// the names on the images, or above two side by side, in order
const names = viewer => viewer.locator('.qiv-names .qiv-label, .qiv-stage > .qiv-pane .qiv-label, .qiv-tile > .qiv-label:not(.qiv-label-quiet)').evaluateAll(labels => labels
  .map(label => ({
    left: (label.closest('.qiv-pane, .qiv-tile') ?? label).getBoundingClientRect().left,
    top: (label.closest('.qiv-pane, .qiv-tile') ?? label).getBoundingClientRect().top,
    // without the image's size
    text: [...label.childNodes].filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join(''),
  }))
  .sort((a, b) => a.top - b.top || a.left - b.left).map(label => label.text));

// The commit page's header: a row per reference, which say how they're called
const header = page => page.getByRole('region', { name: 'What we compare' });
// the reference compared with new
const comparing = (page, name) => expect(header(page).locator('.qa-row.is-compared .qa-side-text')).toHaveText(name);
// the checkboxes of the rows shown: every reference (new always is)
const checkboxes = page => header(page).getByRole('checkbox');
const row = (page, name) => header(page).locator('.qa-row').filter({ has: page.getByRole('button', { name: `${name}: rename`, exact: true }) });

test('shows the references stacked together in the image viewer, compared with the baseline', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  // the baseline is the reference compared, unless the link says new: the images are compared with it
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&compare=alt&selected_views=output-list`);
  const viewer = page.locator('.qiv').first();
  const baseline = locator => locator.locator('.qiv-stage > .qiv-pane .qiv-label');
  await expect(baseline(viewer)).toHaveText(/^ref/);
  await expect(header(page).locator('.qa-row.is-base .qa-side-text')).toHaveText('ref');
  await header(page).getByRole('button', { name: 'Make new the baseline' }).click();
  await expect(page).toHaveURL(/base=new/);
  await expect(checkboxes(page)).toHaveCount(3);
  // Together by default: new, then the references in the order of their rows. Tiles are there before their runs.
  await expect(viewer.locator('.qiv-tile')).toHaveCount(3);
  await expect(viewer.getByText(/^Loading/)).toHaveCount(0);
  // new is the baseline, like with one reference. The references are called by their commit, "alt" is the same file as "ref".
  await expect.poll(() => names(viewer)).toEqual(['new', 'ref', 'old', 'alt = ref']);
  await expect(baseline(viewer)).toHaveText(/^new/);
  // how far each image is from the baseline: the square, the brightness
  await expect(viewer.locator('.qiv-tile-note')).toHaveText([/^0\.\d from new$/, /^\d\d\.\d from new$/, /^0\.\d from new$/]);
  const stage = await viewer.locator('.qiv-stage').boundingBox();

  // The modes compare each image with the baseline
  await page.mouse.move(stage.x + 50, stage.y + 50);
  await page.keyboard.press('4');
  await expect(viewer.locator('.qiv-tile .qiv-diff')).toHaveCount(3);
  await page.keyboard.press('2');
  await expect(viewer.getByRole('separator')).toHaveCount(3);
  // t flips through the images from any mode: one at a time, in place, in every run's viewer. The baseline stays.
  await page.keyboard.press('t');
  await expect(viewer.getByRole('radio', { name: /^2 ref/ })).toBeChecked();
  await expect(page.locator('.qiv').nth(1).getByRole('radio', { name: /^2 ref/ })).toBeChecked();
  await expect(viewer.getByText(/One image at a time, in place/)).toBeVisible();
  await page.keyboard.press('Shift+T');
  await expect(viewer.getByRole('radio', { name: /1 new$/ })).toBeChecked();
  await page.keyboard.press('1');
  await expect(baseline(viewer)).toHaveText(/^new/);
  // so does the toolbar's button
  await viewer.getByRole('button', { name: 'Flip through' }).click();
  await expect(viewer.getByRole('radio', { name: /^2 ref/ })).toBeChecked();
  await viewer.getByRole('button', { name: 'Flip through' }).click();
  await expect(viewer.getByRole('radio', { name: /^3 old/ })).toBeChecked();
  await page.keyboard.press('Shift+Digit1');
  await page.keyboard.press('1');
  // one at a time in place, in every run's viewer
  await page.mouse.move(stage.x + 50, stage.y + 50);
  await page.keyboard.press('3');
  await expect(viewer.getByRole('radio', { name: /1 new$/ })).toBeChecked();
  await page.keyboard.press('t');
  await expect(viewer.getByRole('radio', { name: /^2 ref/ })).toBeChecked();
  await expect(page.locator('.qiv').nth(1).getByRole('radio', { name: /^2 ref/ })).toBeChecked();
  await page.keyboard.press('Shift+Digit3');
  await expect(viewer.getByRole('radio', { name: /^3 old/ })).toBeChecked();
  await page.keyboard.press('1');

  // Clicking a reference's name on an image selects it and makes it the baseline, in every run. Nothing moves.
  await viewer.getByRole('button', { name: /^old/ }).click();
  await comparing(page, 'old');
  await expect(page).toHaveURL(/reference=old/);
  await expect(page).not.toHaveURL(/base=/);
  await expect(baseline(viewer)).toHaveText(/^old/);
  await expect(baseline(page.locator('.qiv').nth(1))).toHaveText(/^old/);
  await expect.poll(() => names(viewer)).toEqual(['new', 'ref', 'old', 'alt = ref']);
  await expect(viewer.locator('.qiv-tile-note').first()).toHaveText(/^\d\d\.\d from old$/);
  expect(await viewer.locator('.qiv-stage').boundingBox()).toEqual(stage);
  // r compares with the next reference: the baseline follows the reference selected
  await page.keyboard.press('r');
  await comparing(page, 'alt');
  await expect(baseline(viewer)).toHaveText(/^alt/);

  // Clicking new's name makes it the baseline again: the reference selected stays
  await viewer.getByRole('button', { name: /^new/ }).click();
  await expect(baseline(viewer)).toHaveText(/^new/);
  await expect(page).toHaveURL(/base=new/);
  await comparing(page, 'alt');
  // ...and r then only changes the reference selected
  await page.keyboard.press('r');
  await comparing(page, 'ref');
  await expect(baseline(viewer)).toHaveText(/^new/);
  await expect.poll(() => names(viewer)).toEqual(['new', 'ref', 'old', 'alt = ref']);
  // the baseline button, on a reference's row
  await header(page).getByRole('button', { name: 'Make old the baseline' }).click();
  await expect(baseline(viewer)).toHaveText(/^old/);
  await viewer.getByRole('button', { name: /^new/ }).click();
  await expect(baseline(viewer)).toHaveText(/^new/);
  await comparing(page, 'old');

  // A pair alone: the viewer for two images, then all of them again
  await viewer.getByTitle(/^new and ref[.:]/).first().click();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(0);
  await expect(viewer.getByRole('button', { name: 'Blind test' })).toBeVisible();

  // Dragging a row by its name, before the first: it reorders the images, the pair shown alone stays the same two,
  // the baseline stays the baseline
  await row(page, 'alt').locator('.qa-row-label').dragTo(row(page, 'ref'), { targetPosition: { x: 100, y: 4 } });
  await expect.poll(() => header(page).locator('.qa-row .qa-side-text').allTextContents()).toEqual(['new', 'alt', 'ref', 'old']);
  await expect.poll(() => names(viewer)).toEqual(['new', 'ref = alt']);
  await viewer.getByRole('button', { name: 'All 4 images' }).click();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(3);
  await expect.poll(() => names(viewer)).toEqual(['new', 'alt', 'ref = alt', 'old']);
  await expect(baseline(viewer)).toHaveText(/^new/);
  await expect(page.locator('.qiv').nth(1).locator('.qiv-tile')).toHaveCount(3);
  // ...also when a reference is the baseline, and also after: below the last half of a row
  await viewer.getByRole('button', { name: /^old/ }).click();
  await expect(baseline(viewer)).toHaveText(/^old/);
  await row(page, 'alt').locator('.qa-row-label').dragTo(row(page, 'old'), { targetPosition: { x: 100, y: 30 } });
  await expect.poll(() => header(page).locator('.qa-row .qa-side-text').allTextContents()).toEqual(['new', 'ref', 'old', 'alt']);
  await expect.poll(() => names(viewer)).toEqual(['new', 'ref', 'old', 'alt = ref']);
  await expect(baseline(viewer)).toHaveText(/^old/);
  await expect(baseline(page.locator('.qiv').nth(1))).toHaveText(/^old/);
  await page.screenshot({ path: test.info().outputPath('together.png') });

  // Leaving a reference out, then one at a time: the reference alone, like before
  // (the URL holds it: the box changes once the page has)
  await header(page).getByRole('checkbox', { name: 'Show alt' }).click();
  await expect(header(page).getByRole('checkbox', { name: 'Show alt' })).not.toBeChecked();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(2);
  await header(page).getByRole('button', { name: 'Actions on ref' }).click();
  await page.getByRole('menuitem', { name: /Show one reference at a time/ }).click();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(0);
  await expect(page).toHaveURL(/together=0/);
  // remembered for other pages
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&selected_views=output-list`);
  await expect(viewer.locator('.qiv-pane')).toHaveCount(2);
  await expect(viewer.locator('.qiv-tile')).toHaveCount(0);
  await header(page).getByRole('button', { name: 'Actions on old' }).click();
  await page.getByRole('menuitem', { name: /Show the references together/ }).click();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(2);
  await page.waitForLoadState('networkidle');
});

test('with several references shown, run cards compare the results on one line, and in matrices', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  // the same commits, with a metric
  const with_metrics = structuredClone(commits);
  for (const [hexsha, value] of Object.entries(psnr))
    Object.values(with_metrics[hexsha].batches.default.outputs).forEach(run => { run.metrics = { psnr: value }; });
  delete with_metrics.old.batches.default.outputs[301];
  with_metrics.new.data.qatools_metrics = { main_metrics: ['psnr'], available_metrics: { psnr: { label: 'psnr', smaller_is_better: false } } };
  await page.route(url => /^\/api\/v1\/commit\/\w+$/.test(url.pathname), route => route.fulfill({ json: with_metrics[new URL(route.request().url()).pathname.split('/').pop()] }));
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&compare=alt&selected_views=output-list`);
  const cards = page.locator('.output-card[data-output-id]');
  const side = (card, key) => card.locator(`.qa-strip-side[data-side="${key}"]`);
  // one line per run: each result's value and change vs the baseline, and what's wrong with its run; the header agrees
  await expect(row(page, 'alt').locator('.qa-match')).toHaveText('2 ≠ config');
  await expect(row(page, 'old').locator('.qa-match')).toHaveText('1 no run');
  await expect(side(cards.first(), 'new')).toHaveText('new32.6+4%');
  await expect(side(cards.first(), 'reference')).toHaveText('ref31.4');
  await expect(side(cards.first(), 'reference-2')).toHaveText('old30.6-3%');
  await expect(side(cards.first(), 'reference-3')).toHaveText('alt31.7+1%≠ config');
  await expect(side(cards.nth(1), 'reference-2')).toHaveText('oldno run');
  await expect(page.locator('.qa-metrics-matrix')).toHaveCount(0);
  // Details: the metrics, the best in bold, changes vs the baseline (the reference compared); the settings that differ
  await cards.first().getByRole('button', { name: 'Details' }).click();
  const matrix = cards.first().locator('.qa-metrics-matrix');
  await expect(matrix.locator('tbody tr')).toHaveText(['new32.6+4%', 'ref31.4', 'old30.6-3%', 'alt31.7+1%']);
  await expect(matrix.locator('tr.is-base')).toHaveText('ref31.4');
  await expect(matrix.locator('.is-best .qa-value')).toHaveText('32.6');
  await expect(cards.first().locator('.qa-settings-matrix td.differs')).toHaveText('awb-v2');
  await expect(page.locator('.qa-metrics-matrix')).toHaveCount(1);
  // new as the baseline: the references are compared with it
  await header(page).getByRole('button', { name: 'Make new the baseline' }).click();
  await expect(matrix.locator('tbody tr')).toHaveText(['new32.6', 'ref31.4-4%', 'old30.6-6%', 'alt31.7-3%']);
  // a reference unchecked leaves the metrics too; with one reference shown, cards are as with one reference
  // (the pointer is still on the baseline's button: its tooltip covers the checkboxes once it opens)
  await page.mouse.move(900, 600);
  await expect(page.locator('.bp6-tooltip')).toHaveCount(0);
  await header(page).getByRole('checkbox', { name: 'Show old' }).click();
  await expect(matrix.locator('tbody tr')).toHaveCount(3);
  await header(page).getByRole('checkbox', { name: 'Show alt' }).click();
  await expect(page.locator('.qa-run-comparison')).toHaveCount(0);
  await expect(cards.first().getByText('+4%')).toBeVisible();
  // the Metrics table has a column per result shown
  await header(page).getByRole('checkbox', { name: 'Show alt' }).click();
  await page.goto(`${page.url().replace('selected_views=output-list', 'selected_views=table-kpi')}`);
  const table = page.locator('table');
  await expect(table.locator('thead th.side-header')).toHaveText(['new', 'ref', 'alt']);
  await expect(table.locator('tbody tr').first().locator('td')).toHaveText(['32.6', '31.4-4%', '31.7-3%']);
  await page.waitForLoadState('networkidle');
});

test('keeps the tiles in place while a reference loads', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&selected_views=output-list`);
  const viewer = page.locator('.qiv').first();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(2);
  // it has its name once we know its commit
  await expect(viewer.getByText('Loading ref 2…')).toBeVisible();
  const stage = await viewer.locator('.qiv-stage').boundingBox();
  await expect(viewer.getByText('Loading ref 2…')).toHaveCount(0);
  expect(await viewer.locator('.qiv-stage').boundingBox()).toEqual(stage);
  await page.waitForLoadState('networkidle');
});

test('shows the images of each run in one row, as a contact sheet', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&selected_views=output-list`);
  const viewer = page.locator('.qiv').first();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(2);
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeVisible();

  await page.getByRole('button', { name: 'Show the view options' }).click();
  await page.getByText('Images as a contact sheet').click();
  // one row, without the toolbar until users ask for it
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeHidden();
  const tops = await viewer.locator('.qiv-tile').evaluateAll(tiles => tiles.map(tile => tile.getBoundingClientRect().top));
  expect(new Set(tops).size).toBe(1);
  await viewer.getByRole('button', { name: 'Show the toolbar' }).click();
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeVisible();
  // remembered
  await page.reload();
  await expect(viewer.locator('.qiv-tile')).toHaveCount(2);
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeHidden();
  // and back, from the images or from above the runs
  await viewer.hover();
  await viewer.getByRole('button', { name: 'Regular view' }).click();
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeVisible();
  await page.getByRole('radiogroup', { name: 'How the runs show' }).getByText('Sheet').click();
  await expect(viewer.getByRole('radiogroup', { name: 'Compare' })).toBeHidden();
  await page.waitForLoadState('networkidle');
});

test('shows another file next to new and all the references: none leaves, and the baseline stays', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  await page.goto(`/${project}/commit/new?reference=ref&compare=old&selected_views=output-list`);
  const viewer = page.locator('.qiv').first();
  const tags = () => viewer.locator('.qiv-stage .qiv-label').evaluateAll(labels => labels.map(label => label.textContent).sort());
  await expect.poll(tags).toEqual(['new', 'old', 'ref']);
  await viewer.hover();
  await viewer.locator('.qiv-compare-button').click();
  // the files of new, or of any reference shown
  const whose = viewer.getByRole('radiogroup', { name: 'Whose images to list' });
  await expect(whose.getByRole('radio')).toHaveText(['new', 'ref', 'old']);
  await whose.getByRole('radio', { name: 'old' }).click();
  await viewer.getByRole('option', { name: /denoise/ }).click();
  await expect.poll(tags).toEqual(['new · image.png', 'old stages/denoise.png', 'old · image.png', 'ref · image.png']);
  await expect(viewer.locator('.qiv-stage > .qiv-pane .qiv-label')).toHaveText('ref · image.png');
  // r changes the baseline of the page: the file stays
  await page.keyboard.press('r');
  await expect(viewer.locator('.qiv-stage > .qiv-pane .qiv-label')).toHaveText('old · image.png');
  await expect.poll(tags).toEqual(['new · image.png', 'old stages/denoise.png', 'old · image.png', 'ref · image.png']);
});
