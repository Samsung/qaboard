// The viewer of binary files (viewers/binary/) on the commit page, against a mocked API: a matrix dumped by C code, that no
// name or header describes, and a file too large to read whole without asking.
import { expect } from './fixtures/test';
import { test, openCommit, loading } from './fixtures/viewer';

// uint16, little endian, a smooth scene. The new run is darker in a corner
const matrix = (width, height, change = 0) => {
  const values = new Uint16Array(width * height);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++)
      values[y * width + x] = 300 + 2 * y + 400 * Math.exp(-((x - width / 3) ** 2 + (y - height / 2) ** 2) / 900) + (x * 7 + y * 13) % 5
        - (x >= width / 2 && y >= height / 2 ? change : 0);
  return Buffer.from(values.buffer);
};

const card_of = page => page.locator('.output-card').first();

test('shows a matrix as an image, says what changed, and keeps what people choose in the link', async ({ page }) => {
  await openCommit(page, {
    qatools_config: { outputs: { visualizations: [{ name: 'Frame', path: 'frame.bin' }] } },
    files: { new: { 'frame.bin': matrix(160, 120, 40) }, ref: { 'frame.bin': matrix(160, 120) } },
  });
  const card = card_of(page);
  await expect(card).toContainText('4,800 values changed (25%), by 40 on average', loading);
  await expect(card.getByRole('tab', { name: 'Image' })).toHaveAttribute('aria-selected', 'true');
  await expect(card.getByLabel('Layout, as text')).toHaveValue('uint16 160x120');
  await expect(card).toContainText('Largest difference: 40');

  await card.getByRole('tab', { name: 'Bytes' }).click();
  await expect(card).toContainText('00000000');
  await expect(page).toHaveURL(/binary.*hex/);
  await page.reload();
  await expect(card.getByRole('tab', { name: 'Bytes' })).toHaveAttribute('aria-selected', 'true', loading);
});

test('reads parts of a large file, and all of it when people ask', async ({ page }) => {
  // what the page asks for: without a range, it's the whole file
  let bytes = 0;
  page.on('request', request => {
    if (!request.url().endsWith('/dump.bin')) return;
    const [, from, to] = /^bytes=(\d+)-(\d+)$/.exec(request.headers().range ?? '') ?? [];
    bytes += from === undefined ? Infinity : Number(to) + 1 - Number(from);
  });
  const large = matrix(2560, 2400);
  await openCommit(page, {
    qatools_config: { outputs: { visualizations: [{ name: 'Dump', path: 'dump.bin' }] } },
    files: { new: { 'dump.bin': large }, ref: {} },
  });
  const card = card_of(page);
  await expect(card).toContainText(/Read .* of 12 MB/, loading);
  expect(bytes).toBeGreaterThan(0);
  expect(bytes).toBeLessThan(large.length / 2);
  await card.getByRole('button', { name: /whole/i }).click();
  await expect(card).not.toContainText(/Read .* of 12 MB/, loading);
  expect(bytes).toBeGreaterThan(large.length * 0.9);
});
