// The Runs page (docs-media/shots.yaml: runs/*): the object detector's trainings, logged with
// qaboard.start_run() in experiments detector/lr-sweep, detector/backbone, detector/warmup,
// detector/small-objects/mosaic and quant/qat-int8.
//
// The snapshot has no trainings: docs-media/demo/training_runs.py creates them on the restored stack before these
// shots, in a few seconds, and deletes them after. Their curves are simulated, not computed (its
// docstring): alt texts and captions say what the page shows, never a training's numbers as the detector's results.
// SHOTS_TRAINING_RUNS=skip leaves them as they are (a stack where they were created with other options).
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { test } from '@playwright/test';
import { shot, type Demo, type Page, type Ui } from './lib';

const DE = 'detection-eval';
const REPO = path.resolve(import.meta.dirname, '..', '..');
const DAY = 24 * 3600 * 1000;

const trainingRuns = (command: 'create' | 'delete') => {
  if (process.env.SHOTS_TRAINING_RUNS === 'skip') return;
  execFileSync('uv', ['run', '-q', path.join(REPO, 'docs-media', 'demo', 'training_runs.py'), command], {
    stdio: 'inherit', timeout: 600_000,
  });
};
test.beforeAll(() => trainingRuns('create'));
// The other shots see the snapshot's world: e.g. the search box's results for "det" would list the trainings' experiments
// in the themes captured after these shots, not in the others
test.afterAll(() => trainingRuns('delete'));

// The server counts the time window from its own clock, the capture's date, days or weeks after T0 (the browser's
// clock is T0): the smallest of the page's windows that still has the oldest training (9 days before T0). Most
// captures show the default, 30 days.
function days(d: Demo): number | undefined {
  const needed = (Date.now() - d.t0.getTime()) / DAY + 10;
  const window = [30, 90, 365].find(w => w >= needed) ?? Math.ceil(needed);
  return window === 30 ? undefined : window;
}

// /kitefin/detector/runs/<experiment>
function runsUrl(d: Demo, experiment: string, query: Record<string, string> = {}) {
  const window = days(d);
  return d.url(DE, `runs/${experiment}`.replace(/\/$/, ''), { ...(window ? { days: String(window) } : {}), ...query });
}

const plots = (page: Page) => page.getByTestId('runs-plots');
const table = (page: Page) => page.getByRole('table', { name: 'Runs' });
const row = (page: Page, label: string) => page.locator(`tr.qa-run[aria-label^="${label}"]`).first();
const panel = (page: Page) => page.locator('.bp6-drawer').first();

// The plots are drawn, the cursor out of the way (it would hover a row, or a plot's points)
async function drawn(ui: Ui) {
  await plots(ui.page).waitFor();
  await ui.cursor.moveTo({ x: 1430, y: 10 });
  await ui.settle();
  await ui.plots();
}

// Opens the run of the row in the panel, compared with another run of the table
async function openCompared(ui: Ui, run: string, reference: string) {
  await drawn(ui);
  await ui.click(row(ui.page, run));
  await panel(ui.page).waitFor();
  await ui.click(panel(ui.page).getByRole('button', { name: /Compare with/ }));
  await ui.click(ui.page.locator('.bp6-popover-content .bp6-menu-item', { hasText: reference }).first());
  await ui.page.getByText(`vs ${reference}`).first().waitFor();
  await ui.cursor.moveTo({ x: 1430, y: 10 });
  await ui.settle();
  await ui.plots();
}

shot('runs/experiments', {
  project: DE,
  url: d => runsUrl(d, 'detector'),
  alt: 'The detector\'s Runs page at "detector": the experiments as a tree on the left (lr-sweep, backbone, warmup, '
    + 'small-objects/mosaic, then quant/qat-int8), with their run counts. On the right, the table of its 16 runs, '
    + 'above their curves, one color per run.',
  caption: 'A project\'s trainings, whatever their commit: the experiments as a tree, the table that '
    + 'picks the best, and the runs\' curves together.',
  viewport: { width: 1440, height: 1000 },
  actions: async ui => {
    // the level's experiments, under it in the tree
    await ui.click(ui.page.getByRole('button', { name: 'Unfold detector', exact: true }));
    await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await drawn(ui);
    await ui.anchor('tree', ui.page.getByRole('navigation', { name: 'Experiments' }));
    await ui.anchor('plots', plots(ui.page));
  },
});

shot('runs/mean-and-range', {
  project: DE,
  url: d => runsUrl(d, 'detector/lr-sweep', { group_by: 'lr', lines: 'mean' }),
  alt: 'The learning rate sweep grouped by lr as Mean and range: a line per learning rate, the mean of 3 seeds in a '
    + 'band. 0.001 ends highest; 0.003 climbs faster, ends lower, and its loss spikes where a seed diverged. The table '
    + 'above splits the 9 runs in 3 groups, each with its mean and spread.',
  caption: 'Group by a parameter, then draw each group as its mean and range: what a learning rate gives over several '
    + 'seeds, not what one seed gave.',
  viewport: { width: 1440, height: 1500 },
  actions: drawn,
  target: page => [plots(page), table(page)],
});

shot('runs/compare', {
  project: DE,
  url: d => runsUrl(d, 'detector/backbone'),
  alt: 'The efficientnet-lite0 run of detector/backbone open on the right, compared with the mobilenet-v3 run: its '
    + 'experiment, commit, who ran it and how long, its checkpoints, its metrics, and its curves with the other '
    + 'run\'s dashed on the same plots.',
  caption: 'Open a run, then compare it with any other: its curves next to the other run\'s, dashed, whatever their '
    + 'commits.',
  viewport: { width: 1440, height: 1000 },
  actions: async ui => {
    await openCompared(ui, 'efficientnet-lite0', 'mobilenet-v3');
  },
});

shot('runs/checkpoints', {
  project: DE,
  url: d => runsUrl(d, 'detector/backbone'),
  alt: 'The Files tab of a run: under Checkpoints and models, checkpoints/best.pt and last.pt, each with its size, '
    + 'Download, and buttons that copy its path and the Python code that loads it. Then the run\'s other files.',
  caption: 'A run\'s checkpoints first in its files: download one, copy its path, or the code that loads it.',
  viewport: { width: 1440, height: 900 },
  actions: async ui => {
    await openCompared(ui, 'efficientnet-lite0', 'mobilenet-v3');
    await ui.click(panel(ui.page).getByRole('tab', { name: /Files/ }));
    await panel(ui.page).getByText('Checkpoints and models').waitFor();
    await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.cursor.moveTo({ x: 1430, y: 10 });
    await ui.settle();
  },
  // the tabs, down to the files' last line
  target: page => [panel(page).getByRole('tablist'), panel(page).getByText('closes the run')],
});

// The validation curves of the sweep, the best run hovered in the table above: its curves come forward, the others
// fade. 16:10, like the landing's tiles (readable at about 370 px wide), which show it too
shot('runs/hover-curves', {
  project: DE,
  url: d => runsUrl(d, 'detector/lr-sweep', { sort: '-metrics.map' }),
  alt: 'The learning rate sweep\'s validation mAP curves, with the best run of the table hovered: its curves are '
    + 'drawn bold, the 8 others faded. The table below lists the runs by mAP, best first.',
  caption: 'Hover a run in the table: its curves come forward in every plot.',
  viewport: { width: 1440, height: 1000 },
  actions: async ui => {
    await drawn(ui);
    await ui.type(ui.page.getByRole('textbox', { name: 'Filter series' }), 'val/mAP');
    await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.settle();
    await ui.plots();
    // the plots' last row and the table's first rows in view, then the best run hovered
    const best = ui.page.locator('tr.qa-run').first();
    await best.evaluate(e => e.scrollIntoView({ block: 'center' }));
    await ui.hover(best, { position: { x: 300, y: 12 } });
    await ui.settle();
    await ui.plots();
  },
  target: async page => {
    const card = (await plots(page).boundingBox())!;
    const first = (await page.locator('[data-testid="runs-plots"] .js-plotly-plot').first().boundingBox())!;
    const width = card.width;
    // from the plots' titles (in the plots) down to the table's first rows
    return { x: card.x, y: first.y - 6, width, height: Math.round(width / 1.6) };
  },
  padding: 0,
});

const media = (page: Page) => panel(page).getByRole('region', { name: 'Logged media' });

// Opens the run compared with another, scrolled to what they logged
async function openMedia(ui: Ui) {
  await openCompared(ui, 'efficientnet-lite0', 'mobilenet-v3');
  await media(ui.page).scrollIntoViewIfNeeded();
  await ui.cursor.moveTo({ x: 1430, y: 10 });
  await ui.settle();
}

// What the run logged at its validations, next to the run it's compared with: the predictions on the validation
// photos, with their labels dashed
shot('runs/logged-media', {
  project: DE,
  url: d => runsUrl(d, 'detector/backbone'),
  alt: 'Logged media of the efficientnet-lite0 run, compared with mobilenet-v3: the timeline of the steps where each '
    + 'logged, over the loss, then val/samples at the last validation, each photo\'s predictions above the other run\'s.',
  caption: 'What a training logged at each validation, next to the run it\'s compared with: here its predictions on '
    + 'three photos, the labels dashed.',
  viewport: { width: 1440, height: 1300 },
  actions: openMedia,
  // the timeline, down to the samples
  target: async page => {
    const top = (await media(page).boundingBox())!;
    const next = (await media(page).getByText('val/per_class', { exact: true }).boundingBox())!;
    return { x: top.x, y: top.y, width: top.width, height: next.y - 12 - top.y };
  },
});

// One photo at every validation of the training, this run's above the other's: the boxes found, then in place
shot('runs/media-evolution', {
  project: DE,
  url: d => runsUrl(d, 'detector/backbone'),
  alt: 'The filmstrip of one validation photo, a street with a truck: its predictions at each validation of the '
    + 'efficientnet-lite0 training, from the first, above mobilenet-v3\'s. First few boxes, some on nothing; then '
    + 'more boxes, closer to the dashed labels.',
  caption: 'Follow one sample over the training: at each validation, the boxes it found, above the other run\'s.',
  viewport: { width: 1440, height: 1300 },
  actions: async ui => {
    await openMedia(ui);
    await ui.click(media(ui.page).getByRole('button', { name: 'Evolution of outdoor/14.jpg' }));
    const strip = ui.page.getByTestId('evolution-strip');
    await strip.waitFor();
    // from the first validation: the strip opens on the step shown, the last
    await strip.evaluate(e => e.querySelectorAll('div').forEach(d => { if (d.scrollWidth > d.clientWidth) d.scrollLeft = 0; }));
    await strip.scrollIntoViewIfNeeded();
    await ui.cursor.moveTo({ x: 1430, y: 10 });
    await ui.settle();
  },
  target: page => page.getByTestId('evolution-strip'),
});
