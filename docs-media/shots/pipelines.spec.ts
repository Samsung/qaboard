// Pipelines on the commit page (docs-media/shots.yaml: commit/pipeline*), on the camera ISP (examples/image-quality).
//
// The snapshot has none: docs-media/demo/calibration_pipeline.py runs three on a commit of their own before these shots,
// one per batch (done, with a failed step, still running), and deletes them after, for the same reasons as
// runs.spec.ts's trainings. SHOTS_CALIBRATION_PIPELINE=skip leaves them as they are (a server they were made on by hand).
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { test } from '@playwright/test';
import { shot, type Demo, type Locator, type Page, type Ui } from './lib';

const IQ = 'image-quality';
const REPO = path.resolve(import.meta.dirname, '..', '..');
const COMMIT = createHash('sha1').update('kitefin/camera-isp:calibrate-noise').digest('hex');

const pipelines = (command: 'create' | 'delete') => {
  if (process.env.SHOTS_CALIBRATION_PIPELINE === 'skip') return;
  execFileSync('uv', ['run', '-q', path.join(REPO, 'docs-media', 'demo', 'calibration_pipeline.py'), command], { stdio: 'inherit', timeout: 600_000 });
};
test.beforeAll(() => {
  test.setTimeout(600_000);
  pipelines('create');
});
test.afterAll(() => pipelines('delete'));

// Against the last release, which has no pipeline: against another batch of the commit, cards would show how the two are defined
const batchUrl = (d: Demo, batch: string) => d.commitUrl(IQ, COMMIT, { reference: 'isp-4-2', view: 'output-list', batch });
// The pipeline's card is the first of its section: after the runs that regressed or improved, when the reference has them
const card = (page: Page) => page.locator('.output-card.bp6-card').filter({ hasText: '(pipeline)' }).first();
const step = (page: Page, name: string) => card(page).getByTestId('pipeline-step').filter({ hasText: name });
const details = (page: Page, text: string) => page.locator('.bp6-popover').filter({ hasText: text });

// From the card's top down to the bottom of `below`, with a margin: as wide as the card
async function cardDownTo(page: Page, below: Locator) {
  const [top, bottom] = [await card(page).boundingBox(), await below.boundingBox()];
  if (!top || !bottom) throw new Error('[commit/pipeline] no card, or no steps');
  return { x: top.x - 8, y: top.y - 8, width: top.width + 16, height: bottom.y + bottom.height + 12 - (top.y - 8) };
}

// The pipeline's card below the bars, and its steps read from pipeline.json (their durations)
async function showPipeline(ui: Ui) {
  // cards load when they're near the screen, and push those below
  await card(ui.page).scrollIntoViewIfNeeded();
  await step(ui.page, 'report').waitFor();
  await ui.settle();
  await card(ui.page).evaluate(e => window.scrollBy(0, e.getBoundingClientRect().top - 150));
  await ui.cursor.moveTo({ x: 1430, y: 10 });
  await ui.settle();
}

// A step's details, open under the steps
async function openStep(ui: Ui, name: string, text: string) {
  await showPipeline(ui);
  await ui.click(step(ui.page, name));
  await details(ui.page, text).waitFor();
  await ui.cursor.moveTo({ x: 1430, y: 10 });
  await ui.settle();
}

shot('commit/pipeline', {
  project: IQ,
  url: d => batchUrl(d, 'default'),
  alt: 'The card of a calibration pipeline: its four steps, all succeeded, calibration-images, calibrate, evaluation-images and report; its '
    + 'metrics; and its plot, the raw noise in the gray patches against their signal, at ISO 100, 3200 and 12800, each with its fitted line.',
  caption: 'A pipeline\'s card has its steps in order. Its metrics and its plot are made from all the runs of its batches.',
  viewport: { width: 1440, height: 1200 },
  actions: async ui => {
    await showPipeline(ui);
    await ui.plots();
  },
  target: page => card(page),
  padding: 8,
});

shot('commit/pipeline-step', {
  project: IQ,
  url: d => batchUrl(d, 'default'),
  alt: 'The details of the calibration-images step, open under the pipeline\'s steps: it succeeded, it runs the batch calibration-images, '
    + '6 runs, with a qa batch command, and a "Show its 6 runs" button.',
  caption: 'A step\'s details give the command it ran. "Show its 6 runs" opens the runs of the batch, in the batch they were put in.',
  viewport: { width: 1440, height: 1000 },
  actions: ui => openStep(ui, 'calibration-images', 'Show its 6 runs'),
  target: page => cardDownTo(page, details(page, 'Show its 6 runs')),
});

shot('commit/pipeline-running', {
  project: IQ,
  url: d => batchUrl(d, 'running'),
  alt: 'The calibration pipeline\'s steps while it runs: calibration-images and calibrate succeeded, evaluation-images has a spinner, and '
    + 'report is grayed out, not started.',
  caption: 'While the pipeline runs, its card follows it, one step after the other.',
  actions: showPipeline,
  target: page => cardDownTo(page, card(page).getByTestId('pipeline-steps')),
});

shot('commit/pipeline-failed', {
  project: IQ,
  url: d => batchUrl(d, 'publish'),
  alt: 'A pipeline whose fifth step, publish_profile, is red after four that succeeded. Its details: Failed, Allowed to fail, the command '
    + 'exited with the code 1, the command, and a button to open the pipeline\'s log.',
  caption: 'A failed step is red. Its details have its exit code and its command, and link to the pipeline\'s log.',
  viewport: { width: 1440, height: 1000 },
  actions: ui => openStep(ui, 'publish_profile', 'Allowed to fail'),
  target: page => cardDownTo(page, details(page, 'Allowed to fail')),
});
