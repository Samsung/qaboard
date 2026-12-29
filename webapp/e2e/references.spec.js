// Several references: the new commit is compared with one at a time, users switch between them in the header's rows
import { test, expect } from './fixtures/test';

const project = 'group/repo';
// this year's dates: names say the others' year
const year = new Date().getFullYear();
const commit = (id, message, branch = 'master') => ({
  id, hexsha: id, project_id: project, branch,
  committer_name: 'Alice', message,
  authored_datetime: `${year}-09-01T10:00:00Z`, committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z',
  batches: {}, data: {}, parents: [],
});
const a = 'a'.repeat(40), b = 'b'.repeat(40), c = 'c'.repeat(40), d = 'd'.repeat(40), e = 'e'.repeat(40), f = 'f'.repeat(40);
const commits = {
  [e]: commit(e, 'Faster tone mapping'),
  [f]: commit(f, 'Night mode', 'feature/night'),
  [a]: commit(a, 'Faster denoiser', 'feature/denoiser'),
  [b]: commit(b, 'Release 1.0'),
  [c]: { ...commit(c, 'Tuning the sharpening', 'tuning/sharpen'), batches: { default: { id: 1, label: 'default', valid_outputs: 12, failed_outputs: 2, running_outputs: 0, pending_outputs: 0, outputs: {}, data: {} } } },
  [d]: commit(d, 'Latest on master'),
};

const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { id: project, data: { qatools_config: {} }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
  '/api/v1/project': { qatools_config: { project: { reference_branch: 'master' } } },
  '/api/v1/milestones': { milestones: [{ id: 1, project, commit: b, batch: 'default', label: 'release 1.0', is_mine: true, shared: false }], favorite_groups: [] },
  '/api/v1/batches': [],
};

test.beforeEach(async ({ page }, testInfo) => {
  testInfo.errors_seen = [];
  page.on('console', msg => msg.type() === 'error' && testInfo.errors_seen.push(msg.text()));
  page.on('pageerror', error => testInfo.errors_seen.push(error.message));
  // names have the year of commits from other years: "master · Sep 1" is this year's
  await page.clock.setFixedTime(new Date('2026-12-26T12:00:00Z'));
  // the release notes' popup would hide the menus
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const id = pathname.match(/^\/api\/v1\/commit\/([0-9a-f]+)$/)?.[1];
    if (id) return route.fulfill({ json: commits[id] });
    // a branch's commits, or those whose id was typed in a picker
    const typed_id = searchParams.get('q')?.match(/^id:(.*)$/)?.[1];
    if (pathname.startsWith('/api/v1/commits')) return route.fulfill({ json: Object.values(commits).filter(({ id }) => !typed_id || id.startsWith(typed_id)) });
    if (pathname.startsWith('/api/v1/project/branches')) return route.fulfill({ json: [] });
    if (pathname.startsWith('/api/v1/commit')) return route.fulfill({ json: commits[d] });
    const key = Object.keys(api).sort((x, y) => y.length - x.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
});

// oxlint-disable-next-line no-empty-pattern
test.afterEach(async ({}, testInfo) => {
  expect(testInfo.errors_seen, 'errors in the browser console').toEqual([]);
});

// The commit page's header: a row for the new results, one per reference
const header = page => page.getByRole('region', { name: 'What we compare' });
// the reference compared with new
const comparing = (page, name) => expect(header(page).locator('.qa-row.is-compared .qa-side-text')).toHaveText(name);
// the checkboxes of the rows shown: every reference (new always is)
const checkboxes = page => header(page).getByRole('checkbox');
const row = (page, name) => header(page).locator('.qa-row').filter({ has: page.getByRole('button', { name: `${name}: rename`, exact: true }) });
// the names of the rows, in order
const row_names = page => header(page).locator('.qa-row .qa-side-text').allTextContents();

test('switch between references', async ({ page }) => {
  await page.goto(`/${project}/commit/${a}?reference=${b}&compare=${c}&compare=${d}`);
  // a milestone is called by its name, the others by their branch: with the date when they aren't its latest
  await expect.poll(() => row_names(page)).toEqual(['new', 'release 1.0', 'tuning/sharpen · Sep 1', 'master']);
  await expect(checkboxes(page)).toHaveCount(3);
  await comparing(page, 'release 1.0');

  await header(page).getByRole('button', { name: 'Make tuning/sharpen · Sep 1 the baseline' }).click();
  await comparing(page, 'tuning/sharpen · Sep 1');
  await expect(page).toHaveURL(new RegExp(`reference=${c}`));
  // it stays in its row
  await expect.poll(() => row_names(page)).toEqual(['new', 'release 1.0', 'tuning/sharpen · Sep 1', 'master']);
  await page.keyboard.press('r');
  await comparing(page, 'master');
  await page.waitForLoadState('networkidle');
});

test('another commit offers the references one had, until they are dismissed', async ({ page }) => {
  const offer = page.getByRole('button', { name: /^Compare with the \d+ references you had$/ });
  await page.goto(`/${project}/commit/${a}?reference=${b}&compare=${c}&compare=${d}`);
  await expect.poll(() => row_names(page)).toEqual(['new', 'release 1.0', 'tuning/sharpen · Sep 1', 'master']);
  await expect(offer).toBeHidden();
  await page.goto(`/${project}/commit/${e}`);
  await expect(offer).toHaveText('Compare with the 3 references you had');
  await expect(checkboxes(page)).toHaveCount(0);
  await offer.click();
  await expect.poll(() => row_names(page)).toEqual(['new', 'release 1.0', 'tuning/sharpen · Sep 1', 'master']);
  await comparing(page, 'release 1.0');
  await expect(offer).toBeHidden();

  // one of them was this commit
  await page.goto(`/${project}/commit/${c}`);
  await expect(offer).toHaveText('Compare with the 2 references you had');
  await page.getByRole('button', { name: 'Forget these references' }).click();
  await expect(offer).toBeHidden();
  await page.goto(`/${project}/commit/${f}`);
  await expect.poll(() => row_names(page)).toHaveLength(2);
  await expect(offer).toBeHidden();
  await page.waitForLoadState('networkidle');
});

test('add a reference, rename what we compare', async ({ page }) => {
  await page.goto(`/${project}/commit/${a}?reference=${b}`);
  await expect(page.getByText('Release 1.0').first()).toBeVisible();
  await header(page).getByRole('button', { name: 'Compare with another reference' }).click();
  await page.getByRole('combobox', { name: /Find a commit/ }).fill(c);
  await page.keyboard.press('Enter');
  await expect(header(page).getByText('Tuning the sharpening').first()).toBeVisible();
  await expect(checkboxes(page)).toHaveCount(2);

  await page.getByRole('button', { name: 'new: rename' }).click();
  await page.getByRole('textbox', { name: 'Name instead of “new”' }).fill('ISP v2');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/label=ISP\+v2|label=ISP%20v2/);
  await expect(page.getByRole('button', { name: 'ISP v2: rename' })).toBeVisible();
  await page.waitForLoadState('networkidle');
});

// What users do with their references: add, duplicate, rename, reorder, remove. Each one keeps one name everywhere.
test('a reference has one name, in its row and the viewers', async ({ page }) => {
  await page.goto(`/${project}/commit/${a}?reference=${c}`);
  await expect(page.getByText('Tuning the sharpening').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'tuning/sharpen · Sep 1: rename' })).toBeVisible();

  await header(page).getByRole('button', { name: 'Compare with another reference' }).click();
  await page.getByRole('combobox', { name: /Find a commit/ }).fill(d);
  await page.keyboard.press('Enter');
  // the baseline stays
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'master']);
  await comparing(page, 'tuning/sharpen · Sep 1');

  // the "⋯" menu: add the first one again
  await row(page, 'tuning/sharpen · Sep 1').getByRole('button', { name: 'Commit and batch actions' }).click();
  await page.getByRole('menuitem', { name: /Add as another reference/ }).click();
  // the copy is next to it, the baseline stays
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'tuning/sharpen · Sep 1 (2)', 'master']);
  await comparing(page, 'tuning/sharpen · Sep 1');

  // renamed, it keeps its name
  await page.getByRole('button', { name: 'tuning/sharpen · Sep 1 (2): rename' }).click();
  await page.getByRole('textbox', { name: /^Name instead of/ }).fill('sharper');
  await page.keyboard.press('Enter');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'sharper', 'master']);

  // dragged by its name before the first: it keeps its name
  await row(page, 'sharper').locator('.qa-row-label').dragTo(row(page, 'tuning/sharpen · Sep 1'), { targetPosition: { x: 100, y: 4 } });
  await expect.poll(() => row_names(page)).toEqual(['new', 'sharper', 'tuning/sharpen · Sep 1', 'master']);
  // one place down: after the half of the next row
  await row(page, 'sharper').locator('.qa-row-label').dragTo(row(page, 'tuning/sharpen · Sep 1'), { targetPosition: { x: 100, y: 30 } });
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'sharper', 'master']);
  // Alt+↓ on a row
  await row(page, 'sharper').locator('.qa-row-label [role="button"]').focus();
  await page.keyboard.press('Alt+ArrowDown');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'master', 'sharper']);

  // Delete removes it, with an undo
  await row(page, 'sharper').locator('.qa-row-label [role="button"]').focus();
  await page.keyboard.press('Delete');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'master']);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'master', 'sharper']);
  await page.waitForLoadState('networkidle');
});

// The menu fades out for 300 ms after a click: it must not take the focus from what people opened meanwhile
test('a name opened while the menu closes stays open', async ({ page }) => {
  await page.goto(`/${project}/commit/${a}?reference=${c}`);
  await row(page, 'tuning/sharpen · Sep 1').getByRole('button', { name: 'Commit and batch actions' }).click();
  const copy = page.getByRole('menuitem', { name: /Add as another reference/ });
  await expect(copy).toBeVisible();
  // in the page: a click from the test could come after the menu closed
  await page.evaluate(() => new Promise(resolve => {
    const timer = setInterval(() => {
      const name = document.querySelector('[aria-label="tuning/sharpen · Sep 1 (2): rename"]');
      if (!name) return;
      clearInterval(timer);
      name.click();
      resolve();
    }, 5);
    [...document.querySelectorAll('[role="menuitem"]')].find(item => item.textContent.includes('Add as another reference')).click();
  }));
  await expect(page.locator('.bp6-popover')).toHaveCount(0);
  await expect(page.getByRole('textbox', { name: /^Name instead of/ })).toBeFocused();
});

test('the "Name these results…" menu item names the row', async ({ page }) => {
  await page.goto(`/${project}/commit/${a}?reference=${c}&compare=${d}`);
  await header(page).getByRole('button', { name: 'Actions on master' }).click();
  await page.getByRole('menuitem', { name: /Name these results/ }).click();
  const field = page.getByRole('textbox', { name: 'Name instead of “master”' });
  await expect(field).toBeFocused();
  await page.waitForTimeout(500);
  await expect(field).toBeFocused();
  await field.fill('night');
  await page.keyboard.press('Enter');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'night']);
  await page.waitForLoadState('networkidle');
});

// jsdom doesn't show it: the popover also says it opens right after the menu opened it, and it listed the commits again
test('the menu shows runs of the commit from another project', async ({ page }) => {
  await page.route('**/api/v1/commit-projects*', route => route.fulfill({ json: [
    { project, commit: a, batches: 1, latest_output_datetime: '2026-09-01T10:00:00Z' },
    { project: 'group/fork', commit: a, batches: 2, latest_output_datetime: '2026-09-01T10:00:00Z' },
  ] }));
  await page.goto(`/${project}/commit/${a}?reference=${c}`);
  await row(page, 'new').getByRole('button', { name: 'Commit and batch actions' }).click();
  await page.getByRole('menuitem', { name: /another project/ }).click();
  await expect(page.getByRole('combobox', { name: 'Find a project' })).toBeFocused();
  await expect(page.locator('.bp6-menu')).toHaveCount(0);
  await expect(page.getByRole('option')).toHaveCount(1);
  await page.keyboard.type('fork');
  await expect(page.getByRole('option')).toContainText('group/fork');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/new_project=group(\/|%2F)fork/);
  await page.waitForLoadState('networkidle');
});

test('the stars of milestones are above each other, whatever else their rows show', async ({ page }) => {
  // two milestones for the reference's results: its row names them, next to the star
  const milestones = ['v1', 'v1 again'].map((label, i) => ({ id: 10 + i, project, commit: c, batch: 'default', label, is_mine: true, shared: false }));
  await page.route('**/api/v1/milestones*', route => route.fulfill({ json: { milestones, favorite_groups: [] } }));
  await page.setViewportSize({ width: 1600, height: 700 });
  await page.goto(`/${project}/commit/${a}?reference=${c}`);
  await expect(header(page).getByText('+1')).toBeVisible();
  const empty = await header(page).getByRole('button', { name: 'Save as a milestone' }).locator('svg').boundingBox();
  const filled = await header(page).getByRole('button', { name: /^Milestone: v1/ }).locator('svg').boundingBox();
  expect(Math.abs(empty.x - filled.x)).toBeLessThan(1);
  await page.waitForLoadState('networkidle');
});

test('rows say why references are there, and scroll when there are many', async ({ page }) => {
  // a milestone, two commits of master, a branch, copies with another batch and a filter
  const refs = [[d], [e], [f], [f, 'night'], [f, '', 'indoor'], [c]];
  const compare = refs.map(([id, batch, filter], i) => `compare[${i}][commit]=${id}${batch ? `&compare[${i}][batch]=${batch}` : ''}${filter ? `&compare[${i}][filter]=${filter}` : ''}`).join('&');
  await page.setViewportSize({ width: 1600, height: 700 });
  await page.goto(`/${project}/commit/${a}?reference=${b}&${compare}`);
  // copies are told apart by their batch, else their filter
  await expect.poll(() => row_names(page)).toEqual(['new', 'release 1.0', 'master', 'master · Sep 1', 'feature/night · Sep 1', 'night', 'feature/night · Sep 1 · indoor', 'tuning/sharpen · Sep 1']);
  await expect(header(page).getByText('7 references')).toBeVisible();
  await expect(header(page).getByText(/more below/)).toBeVisible();
  await page.locator('.qa-comparison-header').screenshot({ path: test.info().outputPath('wide.png') });
  // r reaches those out of sight
  for (const name of ['master', 'master · Sep 1', 'feature/night · Sep 1', 'night', 'feature/night · Sep 1 · indoor', 'tuning/sharpen · Sep 1']) {
    await page.keyboard.press('r');
    await comparing(page, name);
  }
  await expect(row(page, 'tuning/sharpen · Sep 1')).toBeInViewport();
  await header(page).getByRole('button', { name: 'Show all' }).click();
  await expect(header(page).getByText(/more below/)).toHaveCount(0);

  // narrow: nothing overflows the window
  await page.setViewportSize({ width: 900, height: 600 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.locator('.qa-comparison-header').screenshot({ path: test.info().outputPath('narrow.png') });
  await page.waitForLoadState('networkidle');
});

test('drag the new results on a reference to swap them', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 600 });
  await page.goto(`/${project}/commit/${a}?label=ISP%20v2&reference=${c}&compare=${d}&compare=${e}`);
  await expect.poll(() => row_names(page)).toEqual(['ISP v2', 'tuning/sharpen · Sep 1', 'master', 'master · Sep 1']);
  await row(page, 'ISP v2').locator('.qa-row-label').dragTo(row(page, 'master · Sep 1'));
  // names users gave follow their results
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'master', 'ISP v2']);
  // the baseline stays
  await comparing(page, 'tuning/sharpen · Sep 1');
  await expect(header(page).getByText('Faster tone mapping').first()).toBeVisible();
  await page.waitForLoadState('networkidle');
});

// The picker of the reference compared changes it, wherever it is in the list, and calls it by the milestone's name. A milestone that is a reference already is shown, not added twice.
test('a milestone picked replaces the reference compared, not another', async ({ page }) => {
  const pick = async name => {
    await header(page).locator('.qa-row.is-compared .qa-pick').click();
    await page.getByRole('radio', { name: 'Milestones' }).click();
    await page.getByRole('option', { name }).click();
  };
  // c, then d compared, named by users
  await page.goto(`/${project}/commit/${a}?reference=${d}&label_ref=night&compare=${c}&ref_index=1`);
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'night']);
  await comparing(page, 'night');
  await pick('release 1.0');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'release 1.0']);
  await comparing(page, 'release 1.0');
  await expect(page).toHaveURL(new RegExp(`reference=${b}`));
  await expect(page).toHaveURL(new RegExp(`compare=${c}`));

  // ...the first one compared: picking the milestone, a reference already, compares with it
  await header(page).getByRole('button', { name: 'Make tuning/sharpen · Sep 1 the baseline' }).click();
  await comparing(page, 'tuning/sharpen · Sep 1');
  await pick('release 1.0');
  await comparing(page, 'release 1.0');
  await expect.poll(() => row_names(page)).toEqual(['new', 'tuning/sharpen · Sep 1', 'release 1.0']);
});

// Narrow windows drop parts of the rows: what's left stays named, in the screen, and lined up from a row to the next.
test('narrow windows: the rows line up, their picker opens under them', async ({ page }) => {
  for (const width of [1600, 1280, 1000, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(`/${project}/commit/${a}?reference=${c}`);
    await comparing(page, 'tuning/sharpen · Sep 1');
    await expect(header(page).getByText('Tuning the sharpening')).toBeAttached();
    const rows = await header(page).locator('.qa-row').all();
    expect(rows).toHaveLength(2);
    for (const cell of ['.qa-row-context', '.qa-row-who', '.qa-row-batch', '.qa-row-actions']) {
      const [first, second] = await Promise.all(rows.map(row => row.locator(cell).evaluate(element => element.getBoundingClientRect().x)));
      expect(Math.abs(first - second), `${cell} at ${width}px`).toBeLessThan(1);
    }
    await rows[1].locator('.qa-pick').click();
    const picker = page.locator('.qa-picker');
    await expect(picker).toBeVisible();
    const bottom = await rows[1].evaluate(element => element.getBoundingClientRect().bottom);
    await expect.poll(async () => (await picker.boundingBox())?.y, { message: `the picker is under its row at ${width}px` }).toBeGreaterThan(bottom - 12);
    await page.keyboard.press('Escape');
    await expect(picker).toBeHidden();
  }
  // what failed is said in words
  await expect(header(page).getByRole('button', { name: /^Batch: default 2 failed/ })).toBeVisible();
  await page.waitForLoadState('networkidle');
});

// The batches' column is as wide as the longest name shown, while the commits' messages keep some room. Longer names lose
// their middle: their end always shows.
test("long batches' names: whole when there's room, else cut in their middle", async ({ page }) => {
  const batches = ['0.50', '0.75'].map(n => `night-outdoor/guided-denoise-strength-${n}`);
  const tuned = { ...commits[f], batches: Object.fromEntries(batches.map((label, i) => [label, { ...commits[c].batches.default, id: 10 + i, label }])) };
  await page.route(url => url.pathname === `/api/v1/commit/${f}`, route => route.fulfill({ json: tuned }));
  await page.setViewportSize({ width: 2200, height: 800 });
  await page.goto(`/${project}/commit/${a}?reference=${f}&batch_ref=${batches[0]}&compare[0][commit]=${f}&compare[0][batch]=${batches[1]}`);
  await expect(header(page).locator('.qa-batch-name-end')).toHaveText(['-strength-0.50', '-strength-0.75']);
  // read whole at any width
  await expect(header(page).getByRole('button', { name: `Batch: ${batches[0]}` })).toBeVisible();
  const measure = () => header(page).locator('.qa-row').evaluateAll(rows => rows.map(row => {
    const box = selector => row.querySelector(selector)?.getBoundingClientRect();
    const start = row.querySelector('.qa-batch-name > [aria-hidden]');
    const [name, end, batch] = ['.qa-batch-name', '.qa-batch-name-end', '.qa-row-batch'].map(box);
    return {
      x: Math.round(batch.x), message: box('.qa-row-context').width,
      cut: !!start && start.scrollWidth > start.clientWidth, end_shown: !end || end.right <= name.right + 1,
      inside: row.scrollWidth <= row.clientWidth,
    };
  }));
  for (const [width, cut] of [[2200, false], [1440, true], [1000, true]]) {
    await page.setViewportSize({ width, height: 800 });
    // (the filters' width is animated)
    await expect(async () => {
      const rows = await measure();
      expect(rows.some(row => row.cut), `cut at ${width}px`).toBe(cut);
      expect(new Set(rows.map(row => row.x)).size, `the batches line up at ${width}px`).toBe(1);
      for (const row of rows) {
        expect(row.message, `the message keeps some room at ${width}px`).toBeGreaterThan(100);
        expect(row, `at ${width}px`).toMatchObject({ end_shown: true, inside: true });
      }
    }).toPass({ timeout: 5000 });
  }
  await page.waitForLoadState('networkidle');
});

// Names are cut in the middle: a tuning's batches often differ by their end, in short pills too.
test('the batches of a commit are told apart, on phones too', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  const batches = ['0.5', '1.5', '2'].map(n => `denoise strength ${n}`);
  const tuned = { ...commits[f], batches: Object.fromEntries(batches.map((label, i) => [label, { ...commits[c].batches.default, id: 10 + i, label }])) };
  await page.route(url => url.pathname === `/api/v1/commit/${f}`, route => route.fulfill({ json: tuned }));
  await page.goto(`/${project}/commit/${a}?reference=${f}&batch_ref=${batches[0]}&compare[0][commit]=${f}&compare[0][batch]=${batches[1]}&compare[1][commit]=${f}&compare[1][batch]=${batches[2]}`);
  await expect.poll(() => row_names(page)).toEqual(['new', ...batches]);
  const inside = await header(page).locator('.qa-side-end').evaluateAll(ends => ends.map(end => {
    const cell = end.closest('.qa-row-label').getBoundingClientRect(), box = end.getBoundingClientRect();
    return [end.textContent, box.left >= cell.left && box.right <= cell.right];
  }));
  expect(inside).toEqual([[' 0.5', true], [' 1.5', true], [' 2', true]]);
  await page.waitForLoadState('networkidle');
});
