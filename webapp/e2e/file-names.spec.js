// Names of files that mean something else in URLs: browsers cut them at # and ?, and servers decode what follows a %
import { expect } from '@playwright/test';
import { test, openCommit, loading } from './fixtures/viewer';

const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30"><rect width="40" height="30" fill="green"/></svg>';

test('files whose names have %, # and ? open, in the page and in the frame of a report', async ({ page }) => {
  const files = speed => ({
    'a#b %3F?.csv': `t,speed\n0,${speed}\n1,${speed}\n`,
    '50% #1?/report #2.html': '<p>Our report</p><img alt="dot" src="dot.png">',
    '50% #1?/dot.png': svg,
  });
  await page.route('**/dot.png', route => decodeURIComponent(new URL(route.request().url()).pathname).endsWith('/output/50% #1?/dot.png')
    ? route.fulfill({ body: svg, contentType: 'image/svg+xml' })
    : route.fulfill({ status: 404 }));
  await openCommit(page, {
    qatools_config: { outputs: { visualizations: [{ name: 'Table', path: 'a#b %3F?.csv', type: 'csv' }, { name: 'Report', path: '50% #1?/report #2.html' }] } },
    files: { new: files(12.5), ref: files(10) },
  });
  const card = page.locator('.output-card').first();
  await expect(card).toContainText('12.5', loading);
  const report = card.locator('iframe').first().contentFrame();
  await expect(report.getByText('Our report')).toBeVisible(loading);
  await expect.poll(() => report.getByRole('img', { name: 'dot' }).evaluate(img => img.naturalWidth)).toBe(40);
});
