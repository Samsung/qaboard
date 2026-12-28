// The viewer of a time-of-flight camera's frames (viewers/tof/) on the commit page, against a mocked API: per frame, a
// point cloud (three.js) and depth maps, of a box in front of a wall. The box isn't at the same place in the new run,
// the reference's and the ground truth.
import { expect } from '@playwright/test';
import { test, openCommit, loading, picture, test_input_path } from './fixtures/viewer';
import { png } from './fixtures/iiif';

const qatools_config = { outputs: { visualizations: [{ name: 'Depth', type: 'pointcloud/txt' }] } };
const [w, h] = [32, 24];
const depth_at = (x, y, box) => x >= box && x < box + 8 && y >= 8 && y < 16 ? 12 : 20;
const grid = value => Array.from({ length: w * h }, (_, i) => value(i % w, Math.floor(i / w)));

// An organized cloud, as the viewer reads it: ASCII, a point per pixel, so that it can draw it as a mesh
const pcd = box => ['VERSION .7', 'FIELDS x y z rgb', 'SIZE 4 4 4 4', 'TYPE F F F F', 'COUNT 1 1 1 1',
  `WIDTH ${w}`, `HEIGHT ${h}`, 'VIEWPOINT 0 0 0 1 0 0 0', `POINTS ${w * h}`, 'DATA ascii',
  ...grid((x, y) => `${x - w / 2} ${y - h / 2} ${depth_at(x, y, box)} 0.5`), ''].join('\n');
// A depth map: a value per line, then its size
const hex = box => [...grid((x, y) => depth_at(x, y, box)), `width=${w}`, `height=${h}`].join('\n');
const frames = boxes => Object.fromEntries(boxes.flatMap((box, frame) => [
  [`Frame${frame}/pointcloud.pcd`, pcd(box)],
  [`Frame${frame}/depth.hex`, hex(box)],
  [`Frame${frame}/depth.png`, png(w, h, (x, y) => depth_at(x, y, box) === 12 ? [255, 255, 0] : [60, 0, 90])],
]));
const pcmd = values => ({ frames: values.map((pcmd, frame_path_idx) => ({ frame_path_idx, pcmd })) });

const setup = page => openCommit(page, {
  qatools_config,
  files: { new: frames([22, 2]), ref: frames([2, 22]) },
  input_files: { 'Frame0/pointcloud.pcd': pcd(12), 'Frame1/pointcloud.pcd': pcd(12) },
  metrics: { new: pcmd([0.1, 0.4]), ref: pcmd([0.1, 0.12]) },
});

// all of the card on the screen, nothing over it
test.use({ viewport: { width: 1280, height: 1600 } });

test("draws each frame's point clouds in 3D: the new run's, the reference's, the ground truth", async ({ page }) => {
  await setup(page);
  const card = page.locator('.output-card').first();
  // the metric over the frames, for both runs, and the last frame's depth maps
  await expect(card.locator('.js-plotly-plot .scatterlayer .trace')).toHaveCount(2, loading);
  await expect(card.getByRole('heading', { name: 'Frame 1' })).toBeVisible();
  for (const name of ['New', 'Reference'])
    await expect.poll(() => card.getByRole('img', { name, exact: true }).evaluate(img => img.naturalWidth)).toBe(w);

  const truth = page.waitForResponse(`**/${test_input_path}/Frame1/pointcloud.pcd`);
  await card.getByRole('button', { name: 'Show Point Cloud' }).click();
  await expect(card).toContainText('Showing new.', loading);
  const canvas = card.locator('canvas[tabindex="0"]');
  // The wall is in the middle, and the box, closer, sticks out of it: what is drawn goes further on its side. We don't
  // look at the colors, which depend on the lights and materials of three.js. (the camera looks from behind: a box on
  // the left of the depth map is on the right)
  const box_at = async () => {
    const { drawn, left, right } = await picture(canvas);
    return drawn < 50_000 ? 'nowhere' : left < right ? 'left' : 'right';
  };
  const image = async () => (await picture(canvas)).image;
  await expect.poll(box_at, loading).toBe('right');
  await page.keyboard.press('r');
  await expect(card).toContainText('Showing reference.');
  await expect.poll(box_at).toBe('left');

  // the ground truth over it
  await (await truth).finished();
  const alone = await image();
  await page.keyboard.press('g');
  await expect.poll(image).not.toBe(alone);
  await page.keyboard.press('g');
  await expect.poll(image).toBe(alone);

  // another frame: still the reference's
  await card.getByRole('slider').focus();
  await page.keyboard.press('ArrowLeft');
  await expect(card.getByRole('heading', { name: 'Frame 0' })).toBeVisible();
  await expect(card).toContainText('Showing reference.');
  await expect.poll(box_at).toBe('right');

  // as points: a pixel or so each
  await card.locator('#mesh_output').uncheck();
  const drawn = async () => (await picture(canvas)).drawn;
  await expect.poll(async () => { const count = await drawn(); return count > 100 && count < 20_000; }).toBe(true);
  await card.getByRole('button', { name: 'close' }).click();
  await expect(canvas).toBeHidden();
});

test("shows a frame's depth as a heatmap, the new run's or the reference's", async ({ page }) => {
  await setup(page);
  const card = page.locator('.output-card').first();
  await card.getByRole('button', { name: 'Show heatmap' }).click();
  const heatmap = card.locator('.js-plotly-plot').filter({ has: page.locator('.heatmaplayer image') });
  await expect(heatmap).toHaveCount(1, loading);
  await expect(heatmap.locator('.gtitle')).toHaveText('depth @new');
  // the box is closer: its first column on its first row
  const box = () => heatmap.evaluate((gd, near) => gd.data[0].z[8].indexOf(near), 12);
  expect(await box()).toBe(2);
  await page.keyboard.press('r');
  await expect(heatmap.locator('.gtitle')).toHaveText('depth @reference');
  await expect.poll(box).toBe(22);
});
