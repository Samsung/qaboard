// A run that was done again (docs-media/shots.yaml: commit/attempt-tag, logs/attempts), on the inference gateway
// (examples/serving-latency).
//
// The snapshot has none: docs-media/demo/done_again.py runs steady-high three times, in a batch of their own, before
// these shots, and deletes it after. SHOTS_DONE_AGAIN=skip leaves it as it is (a server where it was made by hand).
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { test } from '@playwright/test';
import { shot, type Demo, type Page } from './lib';

const SL = 'serving-latency';
const REPO = path.resolve(import.meta.dirname, '..', '..');

const doneAgain = (command: 'create' | 'delete') => {
  if (process.env.SHOTS_DONE_AGAIN === 'skip') return;
  execFileSync('uv', ['run', '-q', path.join(REPO, 'docs-media', 'demo', 'done_again.py'), command], { stdio: 'inherit', timeout: 900_000 });
};
test.beforeAll(() => {
  test.setTimeout(900_000);   // the first time: cargo builds the gateway
  doneAgain('create');
});
test.afterAll(() => doneAgain('delete'));

const url = (d: Demo, view: 'output-list' | 'logs') => d.commitUrl(SL, d.sha(SL, 'tuned-batching'), { view, batch: 'done-again' });
const tag = (page: Page) => page.getByTestId('attempt-tag').first();
const tooltip = (page: Page) => page.locator('.bp6-tooltip', { hasText: 'This run was done again' });

shot('commit/attempt-tag', {
  project: SL,
  url: d => url(d, 'output-list'),
  alt: 'A run card of the gateway\'s steady-high profile, tagged "attempt 3". The tag\'s tooltip: these are its latest attempt\'s results; '
    + 'attempt 1 failed; attempt 2 succeeded, with its metrics; the logs of earlier attempts are in the Logs view.',
  caption: 'A run done again shows its latest attempt; the tag says how the earlier ones ended and what they measured.',
  actions: async ui => {
    await tag(ui.page).waitFor();
    // before the tooltip opens: scrolling closes it
    await tag(ui.page).evaluate(e => window.scrollBy(0, e.getBoundingClientRect().top - 260));
    await ui.settle();
    await ui.hover(tag(ui.page));
    await tooltip(ui.page).waitFor();
    await ui.settle();
  },
  target: async page => {
    const card = await page.locator('.output-card.bp6-card').first().boundingBox();
    const tip = await tooltip(page).boundingBox();
    if (!card || !tip) throw new Error('[commit/attempt-tag] no card or no tooltip');
    const x = Math.min(card.x, tip.x) - 8;
    const y = Math.min(card.y, tip.y) - 8;
    // The tooltip's size depends on the numbers, which aren't the same in the two themes' runs, and their pictures must have one size
    const size = { width: 820, height: 424 };
    if (tip.x + tip.width > x + size.width || tip.y + tip.height > y + size.height) throw new Error('[commit/attempt-tag] the tooltip doesn\'t fit');
    return { x, y, ...size };
  },
});

// Cropped for a landing tile, about 370 px wide
shot('logs/attempts', {
  project: SL,
  url: d => url(d, 'logs'),
  alt: 'The Logs view of a run of the gateway, cropped: three logs, log.txt, log.attempt2.txt and log.attempt1.txt. The first attempt\'s is '
    + 'open: the gateway-bench command, its first repeat, then the error that ended it: it was stopped.',
  caption: 'A run done again keeps its earlier attempts\' logs, next to its own.',
  viewport: { width: 960, height: 1000 },
  actions: async ui => {
    await ui.click(ui.page.getByText('profiles/steady-high.yaml', { exact: true }).first());
    await ui.click(ui.page.getByRole('radio', { name: 'log.attempt1.txt' }));
    // no focus ring left on it
    await ui.page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.settle();
    await ui.cursor.moveTo({ x: 950, y: 990 });
  },
  // the log and its toolbar
  target: page => page.getByRole('radiogroup').filter({ hasText: 'log.attempt1.txt' }).locator('xpath=../..'),
  padding: 4,
});
