// Running tests and tuning from the web app (docs-media/shots.yaml: tuning/*), on the object detector
// (examples/detection-eval): its int8 model is tuned with `qa optimize` (the tune-int8 batch of int8-percentile).
// Only tuning/launch-to-analysis sends something: its batch runs in the backend's container, and is deleted afterwards.
// The others fill forms and editors, and the server gets no write. The last ones read the sweeps of other projects:
// the inference gateway's batching (tuning/frontier), the camera ISP's denoiser (tuning/by-parameters, parallel-coordinates).
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { clip, shot, type Locator, type Page, type Ui } from './lib';
import { imagePoint, imageRow, newImage, preset, stableBox } from './imageViewer';

const DE = 'detection-eval';
const REPO = path.resolve(import.meta.dirname, '..', '..');

// The server lists the detector's tests from its inputs: the example's, linked into the commits' artifacts while these
// shots are captured (docs-media/demo/webapp_runs.py). tuning/launch-to-analysis also builds what its runs need.
function webappRuns(...args: string[]) {
  execFileSync('uv', ['run', '-q', path.join(REPO, 'docs-media', 'demo', 'webapp_runs.py'), ...args, '--project', DE], {
    stdio: 'inherit', timeout: 900_000,
  });
}
// The experiment the forms fill, and the launch starts
const EXPERIMENT = 'int8-nms';
const GRID = '{\n  "score_threshold": [0.2, 0.3],\n  "nms_iou": [0.5, 0.7]\n}';
const deleteLaunched = () => webappRuns('delete-batch', '--commit', 'int8-percentile', '--label', EXPERIMENT);
test.beforeAll(() => webappRuns('link'));
test.afterAll(() => {
  deleteLaunched();
  webappRuns('unlink');
});

// Only reads reach the server: no batch is started, no batch file saved
// (batch/check validates the form's settings without starting anything)
async function readOnly(page: Page) {
  await page.route('**/api/v1/**', route => {
    const request = route.request();
    const allowed = request.method() === 'GET'
      || /\/api\/v1\/(tests\/group|tests\/batches|user\/|commit\/[0-9a-f]+\/batch\/check)/.test(request.url());
    return allowed ? route.fallback() : route.abort();
  });
}

// Replaces what's in a Monaco editor, as a paste would (typing would auto-indent each line)
async function paste(ui: Ui, editor: Locator, text: string) {
  const { page } = ui;
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], { origin: new URL(ui.demo.baseUrl).origin });
  await page.evaluate(text => navigator.clipboard.writeText(text), text);
  // the editor loads lazily, and shows its first value before it takes input
  const firstLine = text.split('\n')[0];
  await editor.locator('.view-lines').waitFor();
  await ui.settle();
  for (let attempt = 1; ; attempt++) {
    await ui.click(editor);
    // the keys go to the editor once it has the focus
    await editor.evaluate(e => new Promise<void>(resolve => {
      const check = () => (e.contains(document.activeElement) ? resolve() : requestAnimationFrame(check));
      check();
    }));
    await ui.press('Control+a');
    await ui.press('Control+v');
    // the paste lands a moment later, then the editor shows the end of the text
    const lastLine = text.trim().split('\n').at(-1)!.trim();
    await editor.locator('.view-line', { hasText: lastLine }).first().waitFor({ timeout: 5000 }).catch(() => undefined);
    // back to the top: the editor only draws the lines in view
    await ui.press('Control+Home');
    // it scrolls a moment later too
    await editor.locator('.view-line', { hasText: firstLine.trim().split(/\s+/)[0] }).first().waitFor({ timeout: 5000 }).catch(() => undefined);
    await ui.settle();
    // Monaco positions its lines: their order in the DOM isn't the order on screen
    const first = await editor.locator('.view-line').evaluateAll(lines => lines
      .map(l => ({ top: parseFloat((l as HTMLElement).style.top) || 0, text: (l as HTMLElement).innerText }))
      .sort((a, b) => a.top - b.top)[0]?.text ?? '');
    if (first.replace(/\s+/g, ' ').trim() === firstLine.replace(/\s+/g, ' ').trim()) break;
    if (attempt === 3) throw new Error(`[tuning.spec] the editor starts with "${first}" after pasting`);
  }
}

// The Test lists editor, and its side panel
const editor = (page: Page) => page.locator('.monaco-editor').first();

shot('tuning/available-tests', {
  project: DE,
  url: d => d.commitUrl(DE, 'kd-1-3', { view: 'groups' }),
  alt: 'The Test lists editor on Arjun\'s private batches: two int8 batches, the second\'s configs line indented one '
    + 'space too far and underlined in red; under the editor, the error with its line, at the top "1 error" and '
    + '"Unsaved changes"; on the side, the Batches panel lists int8-indoor and int8-small.',
  caption: 'Edit your private batches, or the shared ones, in the browser: mistakes show as you type, before you save.',
  actions: async ui => {
    await readOnly(ui.page);
    await paste(ui, editor(ui.page), [
      '# qa batch int8-indoor, or every int8 batch: qa batch "int8-*"',
      'int8-indoor:',
      '  inputs:',
      '  - slices/indoor',
      '  configs: [int8, size-320]',
      '',
      'int8-small:',
      '  inputs:',
      '  - slices/small-objects',
      '   configs: [int8, size-320]',
      '',
    ].join('\n'));
    await ui.page.getByText(/^1 error$/).waitFor();
    // the mouse away from the editor, the caret hidden by the capture
    await ui.cursor.moveTo({ x: 700, y: 880 });
    await ui.settle();
  },
  // the view, without the commit bar and the sidebar: its title and tabs, the editor and its problems, the side panel
  target: page => [
    page.locator('h1, h2, h3', { hasText: /^Test lists$/ }),
    page.getByRole('list', { name: 'Problems' }),
    page.getByRole('list', { name: 'Batches' }).locator('xpath=ancestor::div[contains(@class, "bp6-section")][1]'),
  ],
  padding: 8,
});

// The form of Run tests / tuning, on the commit where the int8 model was tuned. Opened from the sidebar: the form
// takes the logged-in user when it opens
async function openForm(ui: Ui, { send = false } = {}) {
  if (!send) await readOnly(ui.page);
  await ui.click(ui.page.getByText('Run tests / tuning', { exact: true }).first());
  await ui.page.getByPlaceholder('my-tuning-experiment').waitFor();
  await ui.settle();
  // the form remembers its last values in the user's preferences, synced with the server: a retry would append to them
  const label = ui.page.getByPlaceholder('my-tuning-experiment');
  await label.fill('');
  await ui.type(label, EXPERIMENT);
  // the tests to run: found as we type in the field of batches, Enter adds the match, Escape closes the list
  const clear = ui.page.getByTestId('batch-picker').getByRole('button', { name: 'Clear', exact: true });
  if (await clear.count()) await clear.click();
  await ui.type(ui.page.getByLabel('Find a batch, or type a name'), 'quant-search');
  await ui.press('Enter');
  await ui.press('Escape');
  await ui.page.getByTestId('batch-tests').getByText(/^2 tests$/).waitFor();
  await ui.settle();
}
const form = (page: Page) => page.locator('.bp6-card', { has: page.getByPlaceholder('my-tuning-experiment') }).first();
// The form's button: "Start 8 runs", "Start automated tuning"
const start = (page: Page) => form(page).getByRole('button', { name: /^Start (automated tuning|\d+ runs?|runs)$/ });
// Choose the values edits its JSON with a table, or as text
const valuesMode = (page: Page, mode: 'Table' | 'Text') => form(page).getByRole('radio', { name: mode, exact: true })
  .or(form(page).getByRole('button', { name: mode, exact: true })).first();
// Search automatically edits its YAML with a guided form, or as text
const editMode = (page: Page, mode: 'Guided' | 'YAML') => form(page).getByRole('radio', { name: mode, exact: true })
  .or(form(page).getByRole('button', { name: mode, exact: true })).first();

shot('tuning/auto-form', {
  project: DE,
  url: d => d.commitUrl(DE, 'int8-percentile', { view: 'summary' }),
  alt: 'Run tests / tuning with Search automatically chosen, filled with the int8 model\'s tuning: four parameters with their ranges, '
    + 'AP on small objects and mAP to improve, the model size to keep small, and 20 evaluations, each part ticked green, '
    + 'and the runs it starts counted next to the Start button.',
  caption: 'Automated tuning: the parameters to tune, the metrics to improve and the budget, each ticked once it has '
    + 'what it needs.',
  // tall enough for the whole guided form, and the Start button under it
  viewport: { width: 1440, height: 2000 },
  actions: async ui => {
    await openForm(ui);
    await ui.click(ui.page.getByTestId('tuning-mode-optimize'));
    await ui.settle();
    // examples/detection-eval/qa/tune-int8.yaml, without its header (how to run it from a terminal), pasted as YAML,
    // then shown in the guided form
    await ui.click(editMode(ui.page, 'YAML'));
    await ui.settle();
    const yaml = fs.readFileSync(path.join(REPO, 'examples/detection-eval/qa/tune-int8.yaml'), 'utf8');
    await paste(ui, form(ui.page).locator('.monaco-editor').last(), yaml.slice(yaml.indexOf('evaluations:')));
    await ui.click(editMode(ui.page, 'Guided'));
    // every part of the guided form is ticked
    await expect(form(ui.page).locator('[data-testid^="optimize-step-"][data-done="true"]')).toHaveCount(3);
    // The server checks the form's settings 500 ms after a change, and until it answers the form shows the previous
    // answer: the errors of the configuration before the paste, in a "Fix this to start" callout above the Start
    // button. The shot's box was measured with it, and captured without it.
    await form(ui.page).getByTestId('tuning-check-errors').waitFor({ state: 'hidden' });
    await expect(start(ui.page)).toBeEnabled();
    // no caret, no highlighted word
    await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.cursor.moveTo({ x: 1400, y: 1950 });
    await ui.settle();
  },
  // the two ways to choose values, the guided form with its summary, and the Start button
  target: page => [form(page).getByRole('radiogroup').first(), page.getByTestId('optimize-setup'), start(page)],
  padding: 8,
});

// The Test lists view's "Which tests run?": the commit's ci batch, as `qa batch ci` would run it on this commit
shot('tuning/which-tests-run', {
  project: DE,
  url: d => d.commitUrl(DE, 'int8-percentile', { view: 'groups' }),
  alt: 'The "Which tests run?" panel over the Test lists view: the ci batch resolves to 8 tests on 4 inputs, the '
    + 'indoor, outdoor, warehouse and small-objects slices, each with the fp32 and the int8 model at size 320.',
  caption: 'Check which tests a batch runs on this commit, with all the batch files: its inputs and their configurations.',
  actions: async ui => {
    await readOnly(ui.page);
    await ui.click(ui.page.getByRole('button', { name: /Check any batch or pattern/ }));
    await ui.type(ui.page.getByRole('textbox', { name: 'Batch to check' }), 'ci');
    await ui.press('Enter');
    await ui.page.getByText(/^8 tests$/).waitFor();
    await ui.cursor.moveTo({ x: 1400, y: 540 });
    await ui.settle();
  },
  // the whole window: the drawer over the view, down to the end of the list
  viewport: { width: 1440, height: 560 },
});

// Choose the values: a grid over the detector's score threshold and NMS IoU, on the 2 slices of quant-search
async function fillGrid(ui: Ui) {
  await ui.click(ui.page.getByTestId('tuning-mode-manual'));
  await ui.settle();
  // pasted as text, then shown in the table
  await ui.click(valuesMode(ui.page, 'Text'));
  await ui.settle();
  await paste(ui, form(ui.page).locator('.monaco-editor').last(), GRID);
  await ui.click(valuesMode(ui.page, 'Table'));
  await ui.page.getByTestId('parameters-table').waitFor();
  await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await ui.page.getByTestId('tuning-total').getByText(/^8 runs/).waitFor();
}

shot('tuning/manual-form', {
  project: DE,
  url: d => d.commitUrl(DE, 'int8-percentile', { view: 'summary' }),
  alt: 'The Run tests / tuning form: the quant-search batch ticked, its 2 tests beside it, Choose the values with a '
    + 'table of score_threshold 0.2 and 0.3 by nms_iou 0.5 and 0.7 ("4 combinations"), the label int8-nms, and the '
    + 'Start 8 runs button in the bar at the bottom.',
  caption: 'Run a batch with other parameters: here every combination of 2 score thresholds and 2 NMS IoUs, 8 runs.',
  viewport: { width: 1440, height: 1500 },
  actions: async ui => {
    await openForm(ui);
    await fillGrid(ui);
    await ui.cursor.moveTo({ x: 1400, y: 1450 });
    await ui.settle();
  },
  // from the tests to the Start button
  target: page => [
    page.getByTestId('batch-picker'),
    start(page),
  ],
  // not the callout above
  padding: 8,
});

// A real launch: the grid above runs in the backend's container (8 runs of the int8 model, about a minute, cut from the
// clip), then its Analysis. It needs the detector's inputs and models (webapp_runs.py build: the first time, a few
// minutes). The batch is deleted afterwards: it isn't part of the demo snapshot. Accuracy metrics are the same from
// one recording to the next, latency isn't: the Analysis plots move a little.
clip('tuning/launch-to-analysis', {
  project: DE,
  url: d => d.commitUrl(DE, 'int8-percentile', { view: 'summary' }),
  alt: 'The Run tests / tuning form with a grid of score_threshold by nms_iou on quant-search, 8 runs: Start 8 runs launches it. '
    + 'Then its batch, int8-nms, is picked, and its Tuning analysis says which of the 4 parameter sets is best.',
  caption: 'Start a sweep from the browser, then compare its runs in the Tuning analysis view.',
  dedupeTolerance: 0.01,
  actions: async ui => {
    test.setTimeout(1_200_000);
    webappRuns('build');
    deleteLaunched();
    await openForm(ui, { send: true });
    await fillGrid(ui);
    // from the tests to the Start button, below the commit bars
    await ui.page.getByTestId('batch-picker').evaluate(e => window.scrollBy(0, e.getBoundingClientRect().top - 170));
    await ui.settle();
    await ui.cursor.moveTo({ x: 1300, y: 860 });
  },
  script: async ui => {
    const { page } = ui;
    await ui.caption('A grid of 2 parameters: 8 runs');
    await ui.hold(1500);
    await ui.caption('Start runs it on this commit');
    const launched = page.waitForResponse(r => /\/api\/v1\/commit\/[0-9a-f]+\/batch/.test(r.url()) && r.request().method() === 'POST', { timeout: 600_000 });
    await ui.click(start(page));
    // the runs, cut from the clip
    const response = await launched;
    if (!response.ok()) throw new Error(`[tuning.spec] the batch failed: ${response.status()} ${(await response.text()).slice(-2000)}`);
    // The answer comes once the runs are queued: they end a minute later (cut from the clip too), and the Analysis
    // needs their metrics
    const d = ui.demo;
    await expect.poll(async () => {
      const commit = await page.request.get(`${d.baseUrl}/api/v1/commit/${d.sha(DE, 'int8-percentile')}`, { params: { project: d.slug(DE) } });
      const batches = commit.ok() ? (await commit.json()).batches ?? {} : {};
      const batch = Object.entries(batches).find(([label]) => label.endsWith(EXPERIMENT))?.[1] as { outputs?: Record<string, { is_pending?: boolean }> } | undefined;
      const runs = Object.values(batch?.outputs ?? {});
      return runs.length >= 8 && runs.every(run => !run.is_pending);
    }, { message: `the ${EXPERIMENT} runs end`, timeout: 900_000, intervals: [2_000] }).toBe(true);
    await ui.settle();
    // the page reloads the commit 1 s later
    await ui.hold(1500);
    await ui.caption('Pick its batch');
    const picker = page.locator('.qa-row', { has: page.locator('input#filter-new-input') })
      .getByRole('button', { name: /^Batch:/ });
    await ui.click(picker);
    await ui.click(page.locator('.bp6-popover .bp6-menu-item', { hasText: EXPERIMENT }).first());
    await ui.caption('Its Tuning analysis compares the runs');
    // the sidebar's item (webapp/src/routing/views.js)
    await ui.click(page.getByText(/^Tuning analysis$/i).first());
    // from its title: the page kept the form's scroll
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.getByTestId('tuning-report').waitFor({ timeout: 60_000 });
    await ui.plots({ timeout: 60_000 });
    // off the sidebar's item, whose tooltip would cover the best parameters: right of the page's title
    await ui.cursor.moveTo({ x: 900, y: 110 });
    await ui.hold(3500);
  },
});

// The tune-int8 experiment: `qa optimize`, 20 evaluations of the quant-search batch (int8 at 320 px on outdoor and
// small-objects), the objective is -(AP small + mAP) + 0.005 per MB (examples/detection-eval/qa/tune-int8.yaml)
// The report of an automated tuning (webapp/src/components/tuning/OptimizationReport.jsx)
const report = (page: Page) => page.getByTestId('optimization-report');
// Its headings' levels follow the page's structure (webapp/src/components/headings.jsx): found by their role
const reportPlot = (page: Page, heading: string) => report(page).locator('section', { has: page.getByRole('heading', { name: heading }) })
  .locator('.js-plotly-plot').first();

shot('tuning/analysis', {
  project: DE,
  url: d => d.commitUrl(DE, 'int8-percentile', { batch: 'tune-int8', view: 'optimization' }),
  alt: 'The Tuning analysis of tune-int8: done, 20 of 20 evaluations, the best objective and its metrics against the '
    + 'first evaluation, what this tells you, the best parameters with the ranges searched and their impact, and the '
    + 'convergence of the objective.',
  caption: 'The Tuning analysis of an automated tuning: how it went and what to do next, the best parameters within the '
    + 'ranges searched, and the convergence.',
  viewport: { width: 1440, height: 1800 },
  actions: async ui => {
    await report(ui.page).waitFor();
    await ui.plots();
    await ui.cursor.moveTo({ x: 1420, y: 1750 });
    await ui.settle();
  },
  // from the status down to the convergence plot
  target: page => [
    report(page).getByRole('heading').first(),
    reportPlot(page, 'Convergence'),
  ],
  padding: 8,
});

// Tuning experiments (docs-media/shots.yaml: tuning/*): the Analysis view of a batch of runs with different parameters.

const SL = 'serving-latency';

// A section of the report of a batch that tried several parameters (webapp/src/components/tuning/TuningReport.jsx)
const tradeoffs = (page: Page) => page.getByTestId('tradeoffs');

// Hovers the point of a Plotly plot whose hover text has all these strings in it, in any of its traces
async function hoverPointWith(ui: Ui, plot: Locator, texts: string[]) {
  await ui.plots();
  const position = await plot.evaluate((gd, texts) => {
    const { data, _fullLayout: layout } = gd as unknown as {
      data: Array<{ x: number[]; y: number[]; hovertext?: string[] }>;
      _fullLayout: { xaxis: { _offset: number; d2p(v: number): number }; yaxis: { _offset: number; d2p(v: number): number } };
    };
    // the traces with a hover text for each point: the best trade-offs and the others, not the star over the best
    const points = data.flatMap(({ x, y, hovertext }) => Array.isArray(hovertext) ? hovertext.map((text, i) => ({ x: x[i], y: y[i], text })) : []);
    const at = (i: number) => ({ x: layout.xaxis._offset + layout.xaxis.d2p(points[i].x), y: layout.yaxis._offset + layout.yaxis.d2p(points[i].y) });
    // whole lines: "max_batch: 1" isn't "max_batch: 16"
    const i = points.findIndex(p => texts.every(s => p.text.split('<br>').includes(s)));
    if (i < 0) throw new Error(`no point with ${texts.join(', ')} in ${points.map(p => p.text).join(' | ')}`);
    // Plotly hovers the closest point: when another one almost overlaps it, aim a few pixels away from that one
    const point = at(i);
    const others = points.map((_, j) => at(j)).filter((_, j) => j !== i);
    const closest = others.sort((a, b) => Math.hypot(a.x - point.x, a.y - point.y) - Math.hypot(b.x - point.x, b.y - point.y))[0];
    const distance = closest ? Math.hypot(closest.x - point.x, closest.y - point.y) : Infinity;
    if (distance < 12) {
      const away = distance > 0 ? 4 / distance : 0;
      return { x: point.x + (point.x - closest.x) * away, y: point.y + (point.y - closest.y) * away };
    }
    return point;
  }, texts);
  await ui.hover(plot, { position });
}

// The sharded cache's sweep (examples/serving-latency/story.yaml: cache-sharded, tune-batching): max batch 1, 16 and
// 64 by max delay 0, 250, 1000 and 4000 µs, on steady-high and heavy-tail-high, each the median of 3 repeats. The
// defaults it picked, max batch 16 and 250 µs, are on the frontier of CPU per request and p99.
shot('tuning/frontier', {
  project: SL,
  login: 'kaito',
  url: d => d.commitUrl(SL, 'cache-sharded', {
    batch: 'tune-batching', view: 'optimization',
    query: { selected_metric: 'cpu_per_req', selected_metric2: 'latency_p99' },
  }),
  alt: 'The trade-offs of the tune-batching sweep: one point per configuration of max batch and max delay, CPU '
    + 'per request against p99, the best trade-offs highlighted and joined by a dotted line. The hovered point, max '
    + 'batch 16 and max delay 250 µs, is one of them.',
  caption: 'Each configuration\'s CPU per request against its p99: the defaults picked, max batch 16 and 250 µs of delay, '
    + 'are on the frontier.',
  actions: async ui => {
    await ui.page.getByTestId('tuning-report').waitFor();
    const plot = tradeoffs(ui.page).locator('.js-plotly-plot').first();
    await plot.evaluate(p => window.scrollBy(0, p.getBoundingClientRect().top - 300));
    await ui.settle();
    await hoverPointWith(ui, plot, ['max_batch: 16', 'max_delay_us: 250']);
    await ui.settle();
  },
  target: page => [tradeoffs(page).getByRole('heading').first(), tradeoffs(page).locator('.js-plotly-plot').first()],
});

// Which knob makes the halos? The camera ISP's bilateral-denoise commit raised both the denoise strength (1.6) and the
// detail boost (1.5); its tune-denoise batch is a grid of both, denoise_strength 1.0, 1.3, 1.6, 2.0 by detail_boost
// 1.0, 1.25, 1.5, on sweep-denoise: 4 photos and the slanted edge, at ISO 3200 (examples/image-quality/story.yaml).
// The boost scales what the sharpening adds (qa/isp.py sharpen()): at every denoise strength, more boost gives more edge
// overshoot on the slanted edge, and a stronger denoise gives less (the code run on the story's seed: 7.0% at strength
// 1.0 and boost 1.5, 0.1% at 2.0 and 1.0). On the facade, the boost changes the window frame's edges only, the denoise
// strength the noise everywhere.
const IQ = 'image-quality';
const ISP_STAGE = 'ISP stage (1 raw, 2 demosaic, 3 denoise, 4 sharpen, 5 tone map)';

// Visualizations "By parameters" (webapp/src/components/tuning/ParameterCards.jsx): one card per test, a slider per
// parameter (data-testid="parameter-<name>"), and the card of the run they choose
const parameterCard = (page: Page) => page.getByTestId('parameter-card').first();
const parameterSlider = (page: Page, name: string) => parameterCard(page).getByTestId(`parameter-${name}`).getByRole('slider');
// the card's first visualization, Output (the ISP stage is hidden)
const outputViewer = (page: Page) => parameterCard(page).locator('[id="0-0"]').first();

clip('tuning/by-parameters', {
  project: IQ,
  // the facade's card, detail_boost 1.25, compared with the run of detail_boost 1.0 (pinned): their difference.
  // Pinned and chosen values differ from the start: a run compared with itself shows one image, without the toolbar
  url: d => d.commitUrl(IQ, 'bilateral-denoise', {
    batch: 'tune-denoise', view: 'output-list', filter: 'photos/facade',
    controls: { image_mode: 'difference', show: { [ISP_STAGE]: false } },
    query: {
      by_parameters: '1',
      parameters: JSON.stringify({ denoise_strength: 1.6, detail_boost: 1.25 }),
      pinned: JSON.stringify({ denoise_strength: 1.6, detail_boost: 1.0 }),
    },
  }),
  viewport: { width: 1440, height: 1000 },
  alt: 'The facade\'s card of the tune-denoise sweep, By parameters, zoomed on the window frame: its difference with the '
    + 'run of detail_boost 1.0, pinned. Sliding detail_boost from 1.25 to 1.5 brightens the difference along the frame\'s '
    + 'edges; sliding denoise_strength to 2.0 speckles it everywhere.',
  caption: 'Slide one parameter, the card swaps its run at the same zoom: the detail boost makes the halos, the denoise '
    + 'strength changes the noise.',
  // detail_boost 1.5: the halos
  poster: 4300,
  actions: async ui => {
    const { page } = ui;
    const card = parameterCard(page);
    await card.waitFor();
    await expect(page.getByTestId('compare-with').getByRole('radio', { name: /^pinned:/ })).toBeChecked();
    await card.evaluate(c => window.scrollBy(0, c.getBoundingClientRect().top - 150));
    await ui.settle();
    await preset(ui, outputViewer(page), 'Window frame (halos)');
    // the pixel values show above the images from the first hover on: not while recording, they'd push them down
    await newImage(outputViewer(page)).hover({ position: await imagePoint(outputViewer(page), { x: 50, y: 50 }) });
    await ui.settle();
    // the cursor starts in the card's controls, right of the sliders, where nothing has a tooltip
    const sliders = (await parameterCard(page).getByTestId('parameter-detail_boost').boundingBox())!;
    await ui.cursor.moveTo({ x: sliders.x + sliders.width + 120, y: sliders.y + 16 });
    await ui.settle();
  },
  // the card's sliders, down to its images
  region: async page => {
    await stableBox(imageRow(outputViewer(page)));
    return [parameterCard(page).locator('.qa-test-name'), imageRow(outputViewer(page))];
  },
  script: async ui => {
    const { page } = ui;
    const boost = parameterSlider(page, 'detail_boost');
    const strength = parameterSlider(page, 'denoise_strength');
    await ui.caption('detail_boost 1.25 against 1.0, pinned');
    await ui.cursor.moveTo(boost);
    await ui.hold(1300);
    await ui.caption('1.5: halos along the window frame');
    await ui.click(boost);
    await ui.press('ArrowRight');
    await expect(boost).toHaveAttribute('aria-valuenow', '2');
    await ui.tiles();
    await ui.hold(2300);
    await ui.caption('denoise_strength 2.0: the noise changes everywhere');
    await ui.click(strength);
    await ui.press('ArrowRight');
    await expect(strength).toHaveAttribute('aria-valuenow', '3');
    await ui.tiles();
    await ui.hold(2500);
  },
});

// Tuning analysis of the same sweep, compared by edge overshoot: its parallel coordinates, colored by it. SSIM and the
// runtimes hidden (runtimes are measured: they'd change with each reseed), Overshoot moved next to the parameters.
// 980 px wide: the plot is about 16:10, and its titles still fit.
const parallel = (page: Page) => page.getByTestId('tuning-parallel');

shot('tuning/parallel-coordinates', {
  project: IQ,
  url: d => d.commitUrl(IQ, 'bilateral-denoise', {
    batch: 'tune-denoise', view: 'optimization', query: { selected_metric: 'overshoot' },
  }),
  viewport: { width: 980, height: 900 },
  alt: 'Every parameter set at a glance for the tune-denoise sweep, colored by edge overshoot: 12 lines across PSNR, '
    + 'MTF50, Overshoot, denoise_strength and detail_boost. The line highest on Overshoot ends at denoise_strength 1.0 '
    + 'and detail_boost 1.5; the lowest, marked Best, at 2.0 and 1.0.',
  caption: 'Colored by edge overshoot: the most overshoot comes with the highest detail boost and the weakest denoise.',
  actions: async ui => {
    const { page } = ui;
    await page.getByTestId('tuning-report').waitFor();
    const section = parallel(page);
    await section.getByRole('figure', { name: /colored by Overshoot$/ }).waitFor();
    for (const name of ['SSIM', 'Runtime', 'Run time']) {
      const title = section.getByRole('button', { name: `${name}: options`, exact: true });
      if (!(await title.count())) continue;
      await ui.click(title);
      await ui.click(page.getByRole('menuitem', { name: 'Hide', exact: true }));
      await ui.settle();
    }
    // its menu stays open while it moves
    await ui.click(section.getByRole('button', { name: 'Overshoot: options', exact: true }));
    await ui.click(page.getByRole('menuitem', { name: 'Move right', exact: true }));
    await ui.press('Escape');
    await expect(page.getByRole('menuitem', { name: 'Move right', exact: true })).toHaveCount(0);
    await expect(section.getByRole('figure')).toHaveAttribute('aria-label',
      /\(PSNR, MTF50, Overshoot, denoise_strength, detail_boost\), colored by Overshoot$/);
    // no focus ring on the title, the mouse off the lines
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.cursor.moveTo({ x: 960, y: 890 });
    await ui.settle();
  },
  target: page => parallel(page),
  padding: 8,
});
