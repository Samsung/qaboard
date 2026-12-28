// QA-Board in the conversation: drives the pages of the app of `qa mcp` (projects, commits, runs, tunings...) in the same host
// as check.js, and fails if one breaks or asks for more than tools that read.
const assert = require('assert');
const { NEW, run } = require('./open');

run(async ({ open, fake }) => {
  // QA-Board in the conversation: from the projects to a commit, its runs, one of them, the next, and back
  let { page, frame, errors, events, calls, looking } = await open('open_qaboard', {});
  await page.screenshot({ path: 'screenshots/home.png', fullPage: true });
  await frame.click('td >> text=group/repo');
  await frame.click('.qa-commit-title >> nth=0');
  await frame.waitForSelector('text=/tests that moved most/');
  await frame.click('role=tab[name=/^Runs/]');
  await frame.waitForSelector('.qa-grid tbody tr');
  await page.screenshot({ path: 'screenshots/runs.png', fullPage: true });
  await frame.click('button:has-text("PSNR")');
  await frame.click('.qa-grid td >> text=night/02');
  await frame.waitForSelector('text=/^\\d of 7$/');
  await frame.waitForSelector('[data-file]');
  await page.waitForTimeout(500);
  await page.screenshot({ path: 'screenshots/run.png', fullPage: true });
  assert.match(await looking(), /run runcqqqqqqqqqqqq of "group\/repo"/);
  await page.keyboard.press('k');
  await frame.waitForSelector('h2:has-text("night/02")', { state: 'detached' });
  for (const tab of ['Metrics', 'Log', 'Details', 'Past runs']) { await frame.click(`role=tab[name=/^${tab}/]`); await page.waitForTimeout(300); }
  await frame.click('button[aria-label="Back"]');
  await frame.waitForSelector('role=tab[name=/^Runs/][selected]');
  await frame.click('role=tab[name="Images"]');
  await frame.waitForSelector('.qa-tile img');
  await page.screenshot({ path: 'screenshots/contact-sheet.png', fullPage: true });
  // elsewhere by its link
  await frame.fill('input[aria-label="Go to"]', `${fake}/group/repo/commit/${NEW}`);
  await page.keyboard.press('Enter');
  await frame.waitForSelector('role=tab[name=/^Runs/][selected]');
  // only tools that read
  const used = new Set((await calls()).map(([name]) => name));
  for (const name of used) assert.ok(['browse', 'compare', 'read_output', 'look_at_output', 'image_access', 'thumbnails'].includes(name), name);
  assert.deepStrictEqual(errors, []);
  // the project's other pages
  ({ page, frame, errors } = await open('browse', { page: 'project', project: 'group/repo' }, 'dark'));
  for (const tab of ['History', 'Runs', 'Inputs', 'Milestones', 'Commits']) {
    await frame.click(`role=tab[name=/^${tab}/]`);
    await page.waitForTimeout(500);
    assert.strictEqual(await frame.locator('[role=alert]').count(), 0, tab);
    await page.screenshot({ path: `screenshots/project-${tab.toLowerCase()}-dark.png`, fullPage: true });
  }
  assert.deepStrictEqual(errors, []);
  // a tuning's results, and the values to try next
  ({ page, frame, errors, events } = await open('tuning_results', { project: 'group/repo', commit: NEW, label: 'tuning/threshold' }));
  await frame.waitForSelector('text=/What each parameter does/');
  await frame.click('button:has-text("Try other values")');
  await frame.fill('label:has-text("Batches") input', 'night');
  await frame.click('button:has-text("Prepare")');
  await frame.click('button:has-text("Open the form")');
  await page.screenshot({ path: 'screenshots/tuning.png', fullPage: true });
  assert.ok((await events()).some(e => e.type === 'open-link' && /prefill|tuning/.test(e.url)), 'people start it in the web app');
  assert.deepStrictEqual(errors, []);
});
