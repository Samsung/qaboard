// Names of files that mean something else in URLs: browsers cut them at # and ?, and servers decode what follows a %
import { expect } from '@playwright/test';
import { test, openCommit, loading } from './fixtures/viewer';

test('files whose names, or folders, have %, # and ? open', async ({ page }) => {
  const files = speed => ({
    'a#b %3F?.csv': `t,speed\n0,${speed}\n1,${speed}\n`,
    '50% #1?/report #2.csv': `t,gain\n0,${speed + 100}\n1,${speed + 100}\n`,
  });
  await openCommit(page, {
    qatools_config: { outputs: { visualizations: [{ name: 'Table', path: 'a#b %3F?.csv', type: 'csv' }, { name: 'Report', path: '50% #1?/report #2.csv' }] } },
    files: { new: files(12.5), ref: files(10) },
  });
  const card = page.locator('.output-card').first();
  await expect(card).toContainText('12.5', loading);
  await expect(card).toContainText('112.5');
});
