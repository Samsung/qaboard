// Drives the app of `qa mcp` in a host that uses the official AppBridge, and fails if the protocol breaks:
// the handshake, sizing, links, messages to the chat, tool calls from the app, fullscreen, and what the app tells the
// model the person looks at. Screenshots in ./screenshots/. Start `python harness.py` first (see README.md).
// the web app's Playwright, and its browser (cd webapp && npx playwright install chromium)
const { chromium } = require(require.resolve('playwright', { paths: [require('path').join(__dirname, '../../webapp')] }));
const assert = require('assert');
const fs = require('fs');
const HOST = process.env.HOST || 'http://127.0.0.1:5199';
const NEW = 'a1b2c3d4' + '0'.repeat(32);
// the run of night/02 by its public id (fake_qaboard.public_id); the reference's runs are older than public ids
const RUN2 = 'runcqqqqqqqqqqqq';

(async () => {
  const fake = await (await fetch(`${HOST}/fake`)).text();
  fs.mkdirSync('screenshots', { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  async function open(tool, args, theme = 'light', query = '') {
    const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
    const errors = [];
    // (but the headless GPU's remarks on the image viewer's difference)
    page.on('console', m => { if (['error', 'warning'].includes(m.type()) && !/GL Driver Message/.test(m.text())) errors.push(m.text()); });
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(`${HOST}/host.html?tool=${tool}&theme=${theme}&args=${encodeURIComponent(JSON.stringify(args))}${query}`);
    await page.waitForFunction(() => window.events?.some(e => e.type === 'result-sent'), null, { timeout: 30000 });
    await page.waitForTimeout(500);
    const events = () => page.evaluate(() => window.events);
    const calls = async () => (await events()).filter(e => e.type === 'tools/call').map(e => [e.name, e.arguments]);
    // what the app last told the model, once the person stopped moving
    const looking = async () => { await page.waitForTimeout(600); return (await events()).filter(e => e.type === 'model-context').at(-1)?.content?.[0]?.text; };
    return { page, frame: page.frames()[1], errors, events, calls, looking };
  }

  // compare: links, a question to the chat, then the app asks the server for a test's outputs
  let { page, frame, errors, events, calls, looking } = await open('compare', { url: `${fake}/group/repo/commit/${NEW}` });
  assert.ok((await events()).some(e => e.type === 'initialized'), 'the app initializes with the host');
  assert.ok((await events()).some(e => e.type === 'size'), 'the app tells the host its size');
  assert.match(await looking(), /the comparison of "group\/repo" "a1b2c3d40000" \(label "default"\)/);
  await frame.click('text=Open the Metrics diff');
  await frame.click('text=Ask about the worst regression');
  await frame.click('td.qa-name >> text=night/02');
  await frame.waitForSelector('.qa-output .qiv canvas', { timeout: 30000 });
  await page.screenshot({ path: 'screenshots/compare.png', fullPage: true });
  let seen = await events();
  assert.ok(seen.some(e => e.type === 'open-link' && e.url.includes('selected_views=table-compare')));
  assert.ok(seen.some(e => e.type === 'message' && e.content[0].text.includes('night/02')));
  assert.deepStrictEqual((await calls()).slice(0, 2), [['look_at_output', { run_id: RUN2, reference_run_id: 12 }], ['look_at_output', { run_id: RUN2, path: 'output.png', reference_run_id: 12 }]]);
  assert.match(await looking(), /the outputs of the test "night\/02" \(run runcqqqqqqqqqqqq, reference run 12\); the file "output.png" of run runcqqqqqqqqqqqq/);
  assert.deepStrictEqual(errors, []);

  // another output of the test opens in the web app's viewer, from the files' content
  await frame.click('.qa-output button:has-text("junit.xml")');
  await frame.waitForSelector('.qa-junit', { timeout: 30000 });
  assert.deepStrictEqual((await calls()).at(-1), ['read_output', { run_id: RUN2, path: 'junit.xml', reference_run_id: 12 }]);
  assert.match(await frame.locator('.qa-junit').innerText(), /Failed/);
  await page.screenshot({ path: 'screenshots/compare-junit.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // fullscreen and back: the host is asked, the app follows what it says
  await frame.click('text=Fullscreen');
  await frame.waitForSelector('text=Exit fullscreen');
  await page.screenshot({ path: 'screenshots/fullscreen.png' });
  await frame.click('text=Exit fullscreen');
  await frame.waitForSelector('text=Fullscreen');
  assert.deepStrictEqual((await events()).filter(e => e.type === 'display-mode').map(e => e.mode), ['fullscreen', 'inline']);
  assert.deepStrictEqual(errors, []);

  // results are data: HTML in a project's metric units, test names or messages doesn't run, shapes we don't expect don't break the page
  await page.evaluate(() => window.bridge.sendToolResult({
    content: [{ type: 'text', text: 'x' }, { type: 'image', data: '"><img src=x onerror="window.parent.pwned=1">', mimeType: 'image/png' }],
    structuredContent: {
      view: 'compare', project: '<img src=x onerror="window.parent.pwned=1">', status: 'complete', messages: ['<b id=injected>m</b>', { a: 1 }],
      commit: { id: 'abc', message: '<b id=injected>', runs: { total: '<b id=injected>' } }, reference: { id: 'def', name: '<b id=injected>' },
      metrics: [{ metric: '<b id=injected>', suffix: '<img src=x id=injected onerror="window.parent.pwned=1">', new: 1, ref: 2, delta_relative: -0.5,
                  median: 'worse', consistency: '<b id=injected>', tests: { better: '<b id=injected>', worse: 1, same: 0 }, smaller_is_better: false }, 'not a metric'],
      movers: [{ metric: { not: 'a name' }, regressions: [{ run_id: '<b id=injected>', test: '<b id=injected>', new: 1, ref: 2, delta_relative: -0.5 }], improvements: 'none' }],
      failed: 0, links: {},
    },
  }));
  await page.waitForTimeout(500);
  assert.strictEqual(await frame.locator('#injected').count(), 0, 'HTML from results is shown as text');
  assert.strictEqual(await page.evaluate(() => window.pwned), undefined, 'scripts from results never run');
  assert.ok((await frame.locator('table').first().innerText()).includes('<img src=x'), 'the text is still shown');
  assert.strictEqual(await frame.locator('.qa-output').count(), 0, 'a new result is a new page');

  // metric_history, in the dark
  ({ page, frame, errors, events, looking } = await open('metric_history', { project: 'group/repo', label: 'nightly' }, 'dark'));
  assert.strictEqual(await frame.locator('circle').count(), 3);
  await frame.locator('circle').first().hover();
  assert.match(await frame.locator('.qa-tip').innerText(), /click: open/);
  await frame.click('text=/Ask about a1b2c3d4/');
  await page.screenshot({ path: 'screenshots/history-dark.png', fullPage: true });
  assert.ok((await events()).some(e => e.type === 'message' && e.content[0].text.includes('compare')));
  assert.match(await looking(), /over 3 commits \(label "nightly"\)/);
  assert.deepStrictEqual(errors, []);

  // look_at_output on an image: the web app's image viewer, on the image QA-Board streams. The host lets the frame
  // reach what the app declared (QA-Board), the server gave a token for these two images
  ({ page, frame, errors, calls, looking } = await open('look_at_output', { run_id: 2, path: 'output.png' }));
  await frame.waitForSelector('text=/streamed from QA-Board/', { timeout: 30000 });
  assert.deepStrictEqual(await calls(), [['image_access', { run_id: 2, path: 'output.png', reference_run_id: 12 }]]);
  // the image's own size, not the preview's: its tiles. The labels give it in their tooltip (on them when the sizes differ)
  await frame.waitForSelector('.qiv-label[title*="640×480"]');
  const labels = (await frame.locator('.qiv-label').allInnerTexts()).map(label => label.trim());
  assert.deepStrictEqual(labels.slice(0, 2), ['new · run 2', 'reference · run 12']);
  await page.waitForTimeout(800);
  await page.screenshot({ path: 'screenshots/images.png', fullPage: true });
  assert.match(await looking(), /the images side by side/);
  // the model follows where the person zooms, and how they compare
  // with the keys of the viewer that has the focus: the toolbar has no zoom buttons
  await frame.locator('.qiv-zoom').first().focus();
  await page.keyboard.press('+');
  await page.keyboard.press('+');
  await page.waitForTimeout(2000);  // the zoom is animated; said once the image has stayed put
  assert.match(await looking(), /zoomed on the region x=\d+ y=\d+ \d+x\d+ of the 640x480 image \(look_at_output's region=\[\d+, \d+, \d+, \d+\] shows it\)/);
  await frame.click('[title^="Difference, alone"]');
  await page.waitForTimeout(1500);
  assert.match(await looking(), /the images and their difference/);
  await page.waitForTimeout(500);
  await page.screenshot({ path: 'screenshots/images-difference.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // a host that doesn't open the frame to QA-Board, or a server that doesn't give access: the images that were sent,
  // in the same viewer, with the crops of where they differ
  for (const [why, query, setup] of [['the host refuses', '&csp=none', null], ['the server refuses', '', 'has_image_access=0']]) {
    if (setup) await fetch(`${HOST}/fake-set?${setup}`);
    ({ page, frame, calls } = await open('look_at_output', { run_id: 2, path: 'output.png' }, 'light', query));
    await frame.waitForSelector('.qiv canvas', { timeout: 30000 });
    await page.waitForTimeout(1500);
    assert.match(await frame.locator('.qa-images-note').innerText(), /A preview, as it was sent to the chat/, why);
    await frame.click('button:has-text("Difference #1")');
    await frame.waitForSelector('.qiv canvas');
    assert.match(await frame.locator('.qa-images-note').innerText(), /A preview/, why);
    await page.screenshot({ path: `screenshots/images-preview${setup ? '-old-server' : ''}.png`, fullPage: true });
    if (setup) await fetch(`${HOST}/fake-set?has_image_access=1`);
  }

  // two files that aren't a run's: on the person's computer, the app gets the files themselves; in the storage shared
  // with the server, the images it streams
  ({ page, frame, errors, calls, looking } = await open('compare_files', { new: 'after.png', reference: 'before.png' }));
  await frame.waitForSelector('text=/The files themselves/', { timeout: 30000 });
  assert.deepStrictEqual(await calls(), [['read_files', { new: 'after.png', reference: 'before.png' }]]);
  await frame.waitForSelector('.qiv-label[title*="640×480"]');
  assert.deepStrictEqual((await frame.locator('.qiv-label').allInnerTexts()).map(label => label.trim()).slice(0, 2), ['new · after.png', 'reference · before.png']);
  assert.match(await frame.locator('h2').innerText(), /after\.png vs before\.png/);
  assert.match(await looking(), /the file "after.png", next to the reference "before.png"; the images side by side/);
  await page.waitForTimeout(800);
  await page.screenshot({ path: 'screenshots/files-images.png', fullPage: true });
  assert.deepStrictEqual(errors, []);
  ({ page, frame, errors, calls } = await open('compare_files', { new: '/mnt/shared/crème brûlée/after.png', reference: '/mnt/shared/crème brûlée/before.png' }));
  await frame.waitForSelector('text=/streamed from QA-Board/', { timeout: 30000 });
  await page.waitForTimeout(800);
  await page.screenshot({ path: 'screenshots/files-images-storage.png', fullPage: true });
  assert.deepStrictEqual(errors, []);
  ({ page, frame, errors, calls } = await open('compare_files', { new: 'after.json', reference: 'before.json' }));
  await frame.waitForSelector('.qa-bench', { timeout: 30000 });
  assert.deepStrictEqual(await calls(), [['read_files', { new: 'after.json', reference: 'before.json' }]]);
  await page.screenshot({ path: 'screenshots/files-benchmarks.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // outputs without a viewer here: the table of what changed, and the curves of new and reference
  ({ page, frame, errors, calls } = await open('look_at_output', { run_id: 2, path: 'series.json' }));
  assert.match(await frame.locator('table').innerText(), /train\/loss/);
  assert.strictEqual(await frame.locator('.qa-chart svg path').count(), 2 * 3, 'new and reference, for each series');
  assert.deepStrictEqual(await calls(), []);
  await page.screenshot({ path: 'screenshots/series.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // outputs with one: the summary at once, then the viewer
  for (const [path, selector, expected] of [
    ['kitefin.benchmarks.json', '.qa-bench', /export\/png/],
    ['cpu.folded', '.qa-flame-graph', /./],
    ['junit.xml', '.qa-junit', /Failed/],
  ]) {
    ({ page, frame, errors, calls } = await open('look_at_output', { run_id: 2, path }, path === 'cpu.folded' ? 'dark' : 'light'));
    await frame.waitForSelector(selector, { timeout: 30000 });
    assert.match(await frame.locator(selector).first().innerText(), expected);
    assert.deepStrictEqual(await calls(), [['read_output', { run_id: 2, path, reference_run_id: 12 }]]);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `screenshots/${path.split('.')[0]}.png`, fullPage: true });
    assert.deepStrictEqual(errors, [], path);
  }

  // text: a diff with the reference's, unified or side by side
  ({ page, frame, errors } = await open('look_at_output', { run_id: 2, path: 'detections.json' }));
  await frame.waitForSelector('.qa-text', { timeout: 30000 });
  assert.ok(await frame.locator('.qa-text tr.qa-text-added').count() > 0);
  assert.ok(await frame.locator('.qa-text tr.qa-text-removed').count() > 0);
  await page.screenshot({ path: 'screenshots/text.png', fullPage: true });
  await frame.click('button:has-text("Side by side")');
  assert.ok(await frame.locator('.qa-text td.qa-text-added').count() > 0);
  await page.screenshot({ path: 'screenshots/text-side-by-side.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // the files say their type; one opens next to the reference's
  ({ page, frame, errors, calls } = await open('look_at_output', { run_id: 2 }));
  assert.match(await frame.locator('button', { hasText: 'junit.xml' }).innerText(), /junit/);
  await frame.click('button:has-text("junit.xml")');
  await frame.waitForSelector('.qa-junit', { timeout: 30000 });
  assert.deepStrictEqual(await calls(), [['read_output', { run_id: 2, path: 'junit.xml', reference_run_id: 12 }]]);
  await page.screenshot({ path: 'screenshots/files-junit.png', fullPage: true });
  assert.deepStrictEqual(errors, []);

  // results are data in tables too
  await page.evaluate(() => window.bridge.sendToolResult({
    content: [{ type: 'text', text: 'x' }],
    structuredContent: {
      view: 'table', path: '<b id=injected>', run_id: '<b id=injected>', title: '`<img src=x id=injected onerror="window.parent.pwned=1">`',
      summary: ['<b id=injected>', '`</code><b id=injected>`'], columns: ['<b id=injected>'], more: '<b id=injected>',
      rows: [{ cells: ['<b id=injected>', '<img src=x id=injected onerror="window.parent.pwned=1">'], verdict: '"><b id=injected>' }],
      charts: [{ name: '<b id=injected>', new: [[0, '<b>'], [1, 2], [2, 3]], reference: '<b id=injected>' }], links: {},
    },
  }));
  await page.waitForTimeout(500);
  assert.strictEqual(await frame.locator('#injected').count(), 0, 'HTML from results is shown as text');
  assert.strictEqual(await page.evaluate(() => window.pwned), undefined, 'scripts from results never run');
  assert.match(await frame.locator('table').innerText(), /<img src=x/);

  // errors are shown
  ({ frame } = await open('look_at_output', { run_id: 999 }));
  assert.match(await frame.locator('pre').innerText(), /No run 999/);

  await browser.close();
  console.log('OK: the app works with the official AppBridge');
})().catch(e => { console.error(e); process.exit(1); });
