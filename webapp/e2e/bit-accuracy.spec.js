// The Output files view (viewers/bit_accuracy/): a run's files compared with the reference's, against a mocked API.
import { expect } from '@playwright/test';
import { test, openCommit, loading } from './fixtures/viewer';

const reference = {
  'config.txt': 'gain: 2\n',
  'frames/0.txt': 'exposure: 10\nwhite: 512\n',
  'frames/1.txt': 'exposure: 20\n',
  'frames/old.txt': 'exposure: 30\n',
};
const changed = {
  'config.txt': 'gain: 2\n',
  'frames/0.txt': 'exposure: 10\nwhite: 640\n',
  'frames/1.txt': 'exposure: 20\n',
  'frames/new.txt': 'exposure: 40\n',
  'log.txt': 'done\n',
};

test("lists the files that differ from the reference's, and shows their diff", async ({ page }) => {
  await openCommit(page, { files: { new: changed, ref: reference }, view: 'output-files' });
  const card = page.locator('.output-card').first();
  const file = name => card.locator('.bp6-tree-node-content').filter({ has: page.getByText(name, { exact: true }) });

  // the folder with the differences only, closed
  await expect(file('frames')).toBeVisible(loading);
  await expect(card.locator('.bp6-tree-node')).toHaveCount(1);
  await expect(card.getByText('Bit-accurate')).toHaveCount(0);
  await file('frames').locator('.bp6-tree-node-caret').click();
  await expect(card.locator('.bp6-tree-node')).toHaveCount(4);
  for (const name of ['0.txt', 'new.txt', 'old.txt']) await expect(file(name)).toBeVisible();

  // all the files: the identical ones too, and those that aren't checked
  await page.getByLabel('Files to show').getByText('All files').click();
  await expect(file('1.txt')).toBeVisible();
  await expect(file('config.txt')).toBeVisible();
  await expect(file('log.txt')).toContainText('not checked');

  // each state has its color
  const color = name => file(name).locator('[data-icon="document"]').evaluate(node => getComputedStyle(node).color);
  const colors = await Promise.all(['0.txt', 'new.txt', 'old.txt', '1.txt'].map(color));
  expect(new Set(colors).size).toBe(4);

  // the filter
  await page.getByLabel('Filter files by path').fill('diff:frames');
  await expect(file('1.txt')).toHaveCount(0);
  await expect(file('0.txt')).toBeVisible();

  // a click shows the file next to the reference's
  await file('0.txt').click();
  const diff = card.locator('.monaco-diff-editor');
  await expect(diff.locator('.editor.original')).toContainText('white: 512', loading);
  await expect(diff.locator('.editor.modified')).toContainText('white: 640');
});

test('says when a run is bit-accurate', async ({ page }) => {
  // the log isn't checked
  await openCommit(page, { files: { new: { ...reference, 'log.txt': 'done in 2 s\n' }, ref: { ...reference, 'log.txt': 'done in 1 s\n' } }, view: 'output-files' });
  const card = page.locator('.output-card').first();
  await expect(card.getByText('Bit-accurate')).toBeVisible(loading);
  await expect(card).toContainText('No differences with the reference');
});
