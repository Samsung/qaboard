// Opens the runs of gallery.py and a few pages in each browser, checks what people would see and do, and prints a table.
// Run by run.sh, in Playwright's image: node checks.mjs --url http://localhost:3451 --shas '{"new": ..., "reference": ...}'
// --browsers chromium,firefox,webkit  --only videos  --shots <folder>: a screenshot of each, side by side in index.html
import { mkdirSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { parseArgs } from 'node:util';

const playwright = createRequire(new URL('../../webapp/package.json', import.meta.url))('playwright');
const { values: args } = parseArgs({ options: {
  url: { type: 'string' }, shas: { type: 'string' }, only: { type: 'string', default: '' }, shots: { type: 'string' },
  browsers: { type: 'string', default: 'chromium,firefox,webkit' }, password: { type: 'string', default: 'qaboard-dev' },
} });
const shas = JSON.parse(args.shas);
const commit = `/dev/browsers/commit/${shas.new}?reference=${shas.reference}`;
const runs = (filter, view = 'visualizations') => `${commit}&selected_views=${view}&filter=${encodeURIComponent(filter)}`;

// ---- assertions
const timeout = 45_000;
const check = (ok, message) => { if (!ok) throw new Error(message); };
const until = async (what, test, wait = 15_000) => {
  const end = Date.now() + wait;
  for (let last; ;) {
    last = await test().catch(error => { last = error.message; return false; });
    if (last) return last;
    if (Date.now() > end) throw new Error(`not in ${wait / 1000} s: ${what}`);
    await new Promise(resolve => setTimeout(resolve, 150));
  }
};
// How many colors a screenshot of it has: an empty canvas has one or two
const colors = async locator => {
  const image = (await locator.screenshot()).toString('base64');
  return locator.page().evaluate(async image => {
    const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${image}`)).blob());
    const canvas = Object.assign(document.createElement('canvas'), { width: bitmap.width, height: bitmap.height });
    const context = canvas.getContext('2d');
    context.drawImage(bitmap, 0, 0);
    return new Set(new Uint32Array(context.getImageData(0, 0, canvas.width, canvas.height).data.buffer)).size;
  }, image);
};
const draws = (selector, at_least = 30) => async page => {
  const drawn = page.locator(selector).first();
  await drawn.waitFor({ timeout });
  await until(`${selector} shows a picture`, async () => await colors(drawn) >= at_least);
};
const says = (selector, text) => async page => {
  await page.locator(selector).filter({ hasText: text }).first().waitFor({ timeout });
};

// ---- the viewers
const video = must_play => async page => {
  await page.locator('.video-stage').waitFor({ timeout });
  const videos = page.getByLabel('New video').or(page.getByLabel('Reference video'));
  const cannot = page.getByText("Can't play the new video");
  await until('the video loads, or the page says that it cannot play', async () => await cannot.isVisible()
    || await videos.first().evaluate(element => element.readyState >= 2));
  if (await cannot.isVisible()) {
    check(!must_play, 'the browser cannot play it');
    return "can't play: the page says so, and how to convert it";
  }
  // frame by frame, both videos: from the pixels, the disk moves by 5.2 px per frame (gallery.py)
  const disk = () => videos.evaluateAll(elements => elements.map(element => {
    const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 360 });
    const context = canvas.getContext('2d');
    context.drawImage(element, 0, 0, 640, 360);
    const { data } = context.getImageData(0, 185, 640, 1);
    let sum = 0, count = 0;
    for (let x = 0; x < 640; x++) if (Math.min(data[4 * x], data[4 * x + 1], data[4 * x + 2]) > 230) { sum += x; count++; }
    return count ? Math.round(((sum / count + 0.5) / 640 - 0.2) / 0.6 * 74) : null;
  }));
  const frame = page.getByLabel('Frame', { exact: true }), badge = page.getByLabel('Frames shown');
  await page.locator('.video-stage').hover();
  for (let i = 0; i < 10; i++) await page.keyboard.press('ArrowRight');
  await until('both videos show frame 10', async () => /^frame 10 \/ 75/.test(await frame.textContent()) && JSON.stringify(await disk()) === '[10,10]');
  const says_which = await badge.textContent();
  await page.keyboard.press(' ');
  await until('it plays', async () => await videos.first().evaluate(element => element.currentTime > 1));
  await page.keyboard.press(' ');
  await until('paused, both show the same frame', async () => { const [a, b] = await disk(); return a !== null && a === b; });
  return /Frame 10.*both/.test(says_which) ? 'plays, exact frames' : `plays, right frame but says "${says_which.trim()}"`;
};
// Firefox plays nothing on a machine without a sound device, in any page (Playwright's image has none: run.sh --sound)
const has_sound = async page => {
  const blank = await page.context().newPage();
  await blank.setContent('<button>Play</button>');
  await blank.evaluate(() => { document.querySelector('button').onclick = () => { window.sound = new AudioContext(); }; });
  await blank.click('button');
  const running = await until('it plays', () => blank.evaluate(() => window.sound.currentTime > 0), 5000).catch(() => false);
  await blank.close();
  return running;
};
const sound = async page => {
  await draws('.qa-audio-canvas', 3)(page);
  if (!await has_sound(page)) return 'shows the waveforms. NOT TRIED: playing, no sound device here';
  await page.getByRole('group', { name: 'Audio player' }).getByRole('button', { name: 'Play', exact: true }).first().click();
  const time = page.locator('.qa-audio-time').first();
  await until('it plays', async () => Number((await time.textContent()).match(/0:0(\d\.\d+)/)[1]) > 0.5);
  return 'plays';
};
const events = async page => {
  await page.locator('.qa-events-row').first().waitFor({ timeout });
  for (const column of ['time', 'name', 'what']) {
    // times are aligned on their right
    const at = await page.locator(`.qa-events-row .qa-events-${column}`).evaluateAll((cells, side) => cells.map(cell => Math.round(cell.getBoundingClientRect()[side])), column === 'time' ? 'right' : 'left');
    check(at.length >= 4 && Math.max(...at) - Math.min(...at) <= 1, `the column "${column}" isn't aligned: ${at}`);
  }
  return 'its columns are aligned (subgrid)';
};
const tiff = async page => {
  await page.locator('.qiv-stage').first().waitFor({ timeout });
  await until('an image, or why not', async () => await page.getByText('The image server answered').first().isVisible() || await colors(page.locator('.qiv-stage').first()) > 30);
  return 'needs the image server, that this server does not have: the page says so';
};

const image = draws('.qiv-stage');
const viewers = {
  'images/png': image, 'images/jpg': image, 'images/bmp': image, 'images/avif': image, 'images/tiff': tiff,
  'images/webp': draws('.video-viewer, .video-stage'),
  'videos/h264.mp4': video(true), 'videos/h264.mov': video(false), 'videos/h264.mkv': video(false), 'videos/h264-10bit.mp4': video(false),
  'videos/hevc.mp4': video(false), 'videos/vp8.webm': video(true), 'videos/vp9.webm': video(true), 'videos/vp9-lossless-444.webm': video(false),
  'videos/av1.mp4': video(true), 'videos/mpeg4.mp4': video(false),
  'sounds/wav': sound, 'sounds/flac': sound, 'sounds/mp3': sound, 'sounds/m4a': sound, 'sounds/opus': sound,
  'plots/plotly': draws('.js-plotly-plot .main-svg', 10), 'plots/csv': says('.output-card', 'theobromine'),
  'plots/s-parameters': draws('.js-plotly-plot .main-svg', 10), 'plots/spice': draws('.js-plotly-plot .main-svg', 10),
  'numbers/numpy': draws('.field-viewer[data-state="ready"] .qiv-stage'), 'numbers/netcdf': draws('.field-viewer[data-state="ready"] .qiv-stage'),
  '3d/points': draws('.pointcloud-viewer[data-state="ready"] canvas'), '3d/volume': draws('.output-card canvas', 5),
  '3d/trajectory': draws('.gl-container canvas'), '3d/recording': draws('.qa-recording[data-loaded="true"] .qa-recording-canvas'),
  'reports/events': events, 'reports/tests': says('.qa-junit-tree', 'encodes 300'), 'reports/benchmarks': says('.qa-bench-table', 'test_encode'),
  'reports/profile': draws('.d3-flame-graph', 5), 'reports/chat': says('.output-card', 'It draws the page like the others'),
  'reports/text': says('.monaco-editor', 'changed'),
  'reports/html': async page => {
    const report = page.locator('.output-card iframe').first().contentFrame();
    await report.getByText('Written by the new run').waitFor({ timeout });
    await report.getByText('scripts run').waitFor();
  },
};

// ---- what people do on the pages
const list_of_commits = '/dev/browsers/commits?view=commits&from=2026-12-01';
const commit_metric = '[role="presentation"] > .bp6-tag';
const actions = {
  'a tooltip opens on hover, and closes': async page => {
    await page.goto(list_of_commits);
    await page.locator(commit_metric).first().hover({ timeout });
    await page.locator('.bp6-tooltip').waitFor();
    await page.mouse.move(2, 500);
    await page.locator('.bp6-tooltip').waitFor({ state: 'detached' });
  },
  'copy a link': async (page, browser) => {
    await page.goto(runs('reports/text'));
    await page.getByRole('button', { name: 'Copy a link to this page' }).click();
    await page.locator('.bp6-toast').filter({ hasText: /Copied/ }).waitFor();
    // what's in the clipboard: WebKit doesn't let Playwright's pages read it
    if (browser === 'webkit') return 'the page says copied (not read back)';
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    check(copied.includes(shas.new.slice(0, 7)), `copied "${copied}"`);
  },
  // texts open in a new tab, what browsers don't show is saved
  'open and download files': async page => {
    const download = async (run, name) => {
      await page.goto(runs(run, 'output-files'));
      await page.getByRole('button', { name: new RegExp(`^Download ${name}`) }).click({ timeout });
      await page.getByRole('menuitem', { name: 'Download (new)' }).click();
    };
    const [tab] = await Promise.all([page.waitForEvent('popup'), download('reports/text', 'notes.txt')]);
    await tab.getByText('line 0: changed').waitFor();
    const saved = [];
    const listen = opened => opened.on('download', file => saved.push(file.suggestedFilename()));
    listen(page);
    page.context().on('page', listen);
    await download('numbers/numpy', 'field.npy');
    await until('field.npy is saved', async () => saved.includes('field.npy'));
  },
  'pick a date': async page => {
    await page.goto('/dev/browsers/commits');
    const from = page.getByLabel('From (the first day)');
    await from.click();
    await page.locator('.bp6-datepicker, .rdp, [role="grid"]').first().waitFor();
    await from.fill('Dec 1, 2026');
    await from.press('Enter');
    await until('the address has the date', async () => /from=2026-12-01/.test(page.url()));
  },
  'keys: ? and Ctrl+K': async page => {
    await page.goto(runs('reports/text'));
    await page.locator('.output-card').first().waitFor({ timeout });
    await page.keyboard.press('?');
    await page.getByRole('dialog').filter({ hasText: 'Shift' }).first().waitFor();
    await page.keyboard.press('Escape');
    await page.keyboard.press('Control+k');
    await page.getByRole('dialog', { name: 'Search QA-Board' }).waitFor();
  },
  'full screen': async page => {
    await page.goto(runs('images/png'));
    await image(page);
    await page.getByRole('button', { name: 'Full screen (f)' }).click();
    await until('full screen', () => page.evaluate(() => !!document.fullscreenElement));
    await page.keyboard.press('f');
    await until('back', () => page.evaluate(() => !document.fullscreenElement));
  },
  'images zoom together': async page => {
    await page.goto(runs('images/png'));
    await image(page);
    const box = await page.locator('.qiv-stage').first().boundingBox();
    const before = await page.locator('.qiv-stage').first().screenshot();
    await page.mouse.move(box.x + box.width / 4, box.y + box.height / 2);
    for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, -200); await page.waitForTimeout(150); }
    await until('it zoomed', async () => !(await page.locator('.qiv-stage').first().screenshot()).equals(before));
  },
  'commits asked for once': async page => {
    const asked = [];
    page.on('request', request => asked.push(request.url()));
    await page.goto(runs('reports/text'));
    await page.locator('.output-card').first().waitFor({ timeout });
    const times = asked.filter(url => url.includes(`/api/v1/commit/${shas.new}`)).length;
    check(times === 1, `${times} times`);
  },
};

// ---- phones: 390 px wide, with a finger
const phone_pages = { home: '/', commits: '/dev/browsers/commits', 'a commit': commit, 'its images': runs('images/png'), 'its videos': runs('videos/h264.mp4'), metrics: `${commit}&selected_views=metrics-table`, trends: '/dev/browsers/trends', runs: '/dev/browsers/runs' };
const on_phone = Object.fromEntries(Object.entries(phone_pages).map(([name, path]) => [`phone: ${name}`, async page => {
  await page.goto(path);
  await page.locator('main, .bp6-card').first().waitFor({ timeout });
  await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => undefined);
  await until('nothing goes over the side', async () => await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
}]));
on_phone['phone: a tap shows a tooltip'] = async page => {
  await page.goto(list_of_commits);
  await page.locator(commit_metric).first().tap({ timeout });
  await page.locator('.bp6-tooltip').first().waitFor();
};

// ---- run them
const NOISE = /status of (403|404|415)|gravatar|not implemented in web backend|Software rasterizer|localStorage|The operation is insecure|due to access control checks|ResizeObserver loop/;
const groups = [
  ...Object.entries(viewers).map(([name, run]) => ({ name, path: runs(name), run })),
  ...Object.entries(actions).map(([name, run]) => ({ name, run })),
  ...Object.entries(on_phone).map(([name, run]) => ({ name, run, phone: true })),
].filter(({ name }) => name.includes(args.only));
const results = {}, screenshots = {};
const names = args.browsers.split(',');
const versions = {};
for (const name of names) {
  const browser = await playwright[name].launch();
  versions[name] = `${name} ${browser.version()}`;
  const seconds = Date.now();
  for (const { name: what, path, run, phone } of groups) {
    const context = await browser.newContext({ baseURL: args.url, viewport: phone ? { width: 390, height: 844 } : { width: 1400, height: 900 }, hasTouch: !!phone });
    if (name === 'chromium') await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    const signed_in = await context.request.post('/api/v1/user/auth/', { form: { username: 'admin', password: args.password }, headers: { Origin: args.url } });
    check(signed_in.ok(), `can't sign in: ${signed_in.status()}`);
    await context.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
    // Playwright's locators crash Firefox without this: FACTS.md
    if (name === 'firefox') await context.addInitScript(() => { delete Element.prototype.ariaLabelledByElements; });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => NOISE.test(error.message) || errors.push(error.message));
    page.on('crash', () => errors.push('the page crashed'));
    let result;
    try {
      if (path) await page.goto(path);
      const note = await run(page, name);
      result = errors.length ? { ok: false, note: `errors: ${errors[0]}` } : { ok: true, note };
    } catch (error) {
      result = { ok: false, note: [error.message.split('\n')[0], ...errors].join('; ') };
    }
    if (args.shots) {
      mkdirSync(args.shots, { recursive: true });
      const file = `${what.replace(/\W+/g, '-')}.${name}.png`;
      await page.screenshot({ path: `${args.shots}/${file}`, timeout: 20_000 }).then(() => { (screenshots[what] ??= {})[name] = file; }, () => undefined);
    }
    (results[what] ??= {})[name] = result;
    console.log(`${result.ok ? 'ok  ' : 'FAIL'} ${name.padEnd(9)} ${what}${result.note ? `: ${result.note}` : ''}`);
    await context.close();
  }
  await browser.close();
  console.log(`---- ${versions[name]}: ${Math.round((Date.now() - seconds) / 1000)} s`);
}

// `ok` alone is for what works entirely
const in_short = ({ ok, note = '' }) => !ok ? 'FAIL'
  : note.startsWith("can't play") ? "can't play, says so" : note.includes('NOT TRIED') ? 'ok, NOT PLAYED' : note.includes('image server') ? 'needs an image server'
    : note.includes('right frame but') ? 'ok, frame number: "?"' : 'ok';
const width = Math.max(...groups.map(({ name }) => name.length));
console.log(`\n${''.padEnd(width)}  ${names.map(name => versions[name].padEnd(26)).join('')}`);
for (const [what, by_browser] of Object.entries(results))
  console.log(`${what.padEnd(width)}  ${names.map(name => in_short(by_browser[name]).padEnd(26)).join('')}`);
if (args.shots) {
  const cell = file => file ? `<td><a href="${file}"><img src="${file}" loading="lazy" width="600"></a></td>` : '<td>none</td>';
  writeFileSync(`${args.shots}/index.html`, `<!doctype html><meta charset="utf-8"><title>Browsers side by side</title><table><tr><th></th>${names.map(name => `<th>${versions[name]}</th>`).join('')}</tr>${
    Object.entries(screenshots).map(([what, files]) => `<tr><th>${what}</th>${names.map(name => cell(files[name])).join('')}</tr>`).join('\n')}</table>`);
  console.log(`\nScreenshots, side by side: ${args.shots}/index.html`);
}
const failed = Object.values(results).flatMap(by_browser => Object.values(by_browser)).filter(({ ok }) => !ok).length;
console.log(`\n${failed ? `${failed} FAILED` : 'All passed'}, of ${groups.length * names.length}`);
process.exit(failed ? 1 : 0);
