// The flame graph viewer on the commit page, against a mocked API: a profile where decode takes longer than the
// reference's, blend less, sharpen is new and legacy_filter was removed. Gzipped: the browser decompresses it.
import { gzipSync } from 'node:zlib';
import { expect } from '@playwright/test';
import { test, openCommit, loading } from './fixtures/viewer';

const path = 'cpu.folded.gz';
const qatools_config = { outputs: { visualizations: [{ name: 'CPU', path }] } };
const profile = stacks => gzipSync(Object.entries(stacks).map(([stack, samples]) => `${stack} ${samples}\n`).join(''));
const files = {
  new: { [path]: profile({ 'main;decode': 60, 'main;render;blend': 30, 'main;render;sharpen': 10 }) },
  ref: { [path]: profile({ 'main;decode': 30, 'main;render;blend': 60, 'main;render;legacy_filter': 10 }) },
};

test("compares a profile with the reference's: colors, zoom, search, both profiles", async ({ page }) => {
  await openCommit(page, { qatools_config, files });
  const charts = page.locator('.flame-graph');
  const chart = charts.first();
  const frame = name => chart.locator(`g.frame[name="${name}"]`);
  const fill = name => frame(name).locator('rect').getAttribute('fill');
  const width = async name => (await frame(name).locator('rect').boundingBox()).width;

  // the new run's frames under "all", colored by how they changed: red takes more, blue less, orange is new
  await expect(chart.locator('g.frame')).toHaveCount(6, loading);
  await expect(charts).toHaveCount(1);
  await expect.poll(() => fill('decode')).toMatch(/^rgb\(220,(\d+),\1\)$/);
  expect(await fill('blend')).toMatch(/^rgb\((\d+),\1,220\)$/);
  expect(await fill('sharpen')).toBe('rgb(255,190,90)');
  // and what took more or less in the table
  const row = name => page.locator('.qa-flame-table tbody tr').filter({ hasText: name });
  await expect(row('decode')).toContainText('+30 pp');
  await expect(row('blend')).toContainText('−30 pp');
  await expect(row('legacy_filter')).toContainText('removed');

  // the frames grow until they fill the graph: measured before the end, their widths would mean nothing
  await expect.poll(async () => await width('main') / (await chart.boundingBox()).width).toBeCloseTo(1, 1);
  // the graph fits in the page
  await expect.poll(() => width('main')).toBeLessThan(960);
  // frames are as wide as their share; a click zooms on one
  // (compared with main's width at that moment: frames grow to theirs when the graph is drawn)
  const share = async name => await width(name) / await width('main');
  await expect.poll(() => share('decode')).toBeCloseTo(0.6, 1);
  await frame('decode').click();
  await expect.poll(() => share('decode')).toBeCloseTo(1, 1);
  await page.getByRole('button', { name: 'Zoom out' }).click();
  await expect.poll(() => share('decode')).toBeCloseTo(0.6, 1);

  // the search highlights its matches and says what they take in both runs
  await page.getByPlaceholder('Highlight frames').fill('blend|sharpen');
  await expect(page.locator('.qa-flame-graph').getByRole('status')).toHaveText('2 frames · 40% of new · 60% of ref');
  await expect.poll(() => fill('blend')).toBe('#E600E6');
  expect(await fill('decode')).not.toBe('#E600E6');

  // one above the other: the reference's has its own frames
  await page.getByLabel('What the flame graph shows').selectOption('both');
  await expect(charts).toHaveCount(2);
  await expect(chart).not.toContainText('legacy_filter');
  await expect(charts.nth(1)).toContainText('legacy_filter');
});
