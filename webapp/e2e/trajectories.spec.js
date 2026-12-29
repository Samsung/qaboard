// The 6DoF trajectory viewer (viewers/slam/) on the commit page, against a mocked API: the new run drifts away from the
// ground truth, the reference much less.
import { expect } from './fixtures/test';
import { test, openCommit, loading, picture } from './fixtures/viewer';

const path = 'poses.tsv';
const qatools_config = { outputs: { visualizations: [{ name: 'Trajectory', path, type: '6dof/txt' }] } };

// A loop of 12 m by 6 m, as the viewer reads it: tab-separated, a column per axis
const columns = ['t', 'q_w', 'q_x', 'q_y', 'q_z', 'x', 'y', 'z'];
const trajectory = drift => [columns, ...Array.from({ length: 101 }, (_, i) => {
  const angle = 2 * Math.PI * i / 100;
  return [i / 10, Math.cos(angle / 2), 0, 0, Math.sin(angle / 2), 6 * Math.cos(angle) + drift * i / 100, 3 * Math.sin(angle), drift * i / 200].map(v => v.toFixed(4));
})].map(row => row.join('\t')).join('\n');
const files = {
  new: { [path]: trajectory(4), 'GT_final.txt': trajectory(0) },
  ref: { [path]: trajectory(1) },
};
const metrics = { new: { translation_aape: 1.4 }, ref: { translation_aape: 0.3 } };
// the ground truth's color, the reference's and the new run's (design/sideColors.js)
const colors = [[77, 175, 74], [151, 82, 254], [45, 114, 210]];

// all of the card on the screen, nothing over it
test.use({ viewport: { width: 1280, height: 1300 } });

test("plots the new run's trajectory with the reference's and the ground truth, per axis and in 3D", async ({ page }) => {
  await openCommit(page, { qatools_config, files, metrics });
  const plots = page.locator('.output-card .js-plotly-plot');
  await expect(plots).toHaveCount(2, loading);
  const [axes, scene] = [plots.nth(0), plots.nth(1)];

  // per axis: 3 lines for each of the 7
  const lines = axes.locator('.scatterlayer .trace');
  await expect(lines).toHaveCount(21, loading);
  await expect(axes.locator('.legendtext')).toHaveText(['groundtruth', 'ref', 'new']);
  for (const title of columns.slice(1)) await expect(axes.locator('.infolayer').getByText(title, { exact: true })).toBeVisible();
  // where each ends on x: the first pose is left out, the last is where the loop started, plus the drift
  expect(await axes.evaluate(gd => gd.data.filter(trace => trace.yaxis === 'y5').map(trace => [trace.name, trace.x.length, trace.y.at(-1)])))
    .toEqual([['groundtruth', 100, 6], ['ref', 100, 7], ['new', 100, 10]]);

  // in 3D, WebGL really draws the three
  const canvas = scene.locator('.gl-container canvas').first();
  const drawn = async () => (await picture(canvas, colors)).colors;
  await expect.poll(async () => Math.min(...await drawn()), loading).toBeGreaterThan(50);

  // the legend hides a run: on all the axes, and in 3D
  await axes.locator('.legendtoggle').nth(1).click();
  await expect(lines).toHaveCount(14);
  await scene.locator('.legendtoggle').nth(1).click();
  await expect.poll(async () => (await drawn())[1], loading).toBeLessThan(10);
  const before = await drawn();
  expect(before[0]).toBeGreaterThan(50);
  expect(before[2]).toBeGreaterThan(50);

  // dragging turns the scene
  const eye = () => scene.evaluate(gd => gd._fullLayout.scene._scene.getCamera().eye);
  const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
  // Drawing the scene again, as the legend just did, moves its camera for 500 ms: until then Plotly ignores drags
  await expect.poll(() => scene.evaluate(gd => gd._fullLayout.scene._scene.camera.view.lastT() < performance.now()), loading).toBe(true);
  const start = await eye();
  const box = await canvas.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2, { steps: 5 });
  // the scene follows a few frames later, and Plotly saves the view as it's drawn when the mouse is released: on a slow
  // machine, what it was before the drag
  await expect.poll(async () => distance(await eye(), start), loading).toBeGreaterThan(0.3);
  await page.mouse.up();
  await page.mouse.move(0, 0);
  await expect.poll(drawn, loading).not.toEqual(before);
  // the view saved, that the scene then glides a little past
  const saved = await scene.evaluate(gd => gd._fullLayout.scene.camera.eye);
  expect(distance(saved, start)).toBeGreaterThan(0.3);

  // and zooms on an axis
  const range = () => axes.evaluate(gd => gd._fullLayout.xaxis.range);
  const plot = await axes.locator('.nsewdrag').first().boundingBox();
  await page.mouse.move(plot.x + 40, plot.y + 20);
  await page.mouse.down();
  await page.mouse.move(plot.x + 140, plot.y + 22, { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await range())[0]).toBeGreaterThan(0.5);
  const zoomed = await range();

  // redraws keep both: another theme, a narrower card
  const text_color = () => scene.evaluate(gd => gd._fullLayout.font.color);
  const light = await text_color();
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect.poll(text_color).not.toBe(light);
  const width = () => scene.evaluate(gd => gd._fullLayout.width);
  const wide = await width();
  await page.setViewportSize({ width: 700, height: 1300 });
  await expect.poll(width).not.toBe(wide);
  expect(await range()).toEqual(zoomed);
  expect(distance(await eye(), saved)).toBeLessThan(0.01);
});
