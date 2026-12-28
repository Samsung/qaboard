// Opens the app of `qa mcp` in the host of harness.py with a tool's answer: for check.js and browse.js.
// the web app's Playwright, and its browser (cd webapp && npx playwright install chromium)
const { chromium } = require(require.resolve('playwright', { paths: [require('path').join(__dirname, '../../webapp')] }));
const fs = require('fs');
const HOST = process.env.HOST || 'http://127.0.0.1:5199';

// checks({ open, fake: the address of the fake QA-Board }), then exits: with 1 when one fails
exports.run = async checks => {
  let browser;
  try {
    const fake = await (await fetch(`${HOST}/fake`)).text();
    fs.mkdirSync('screenshots', { recursive: true });
    browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
    async function open(tool, args, theme = 'light', query = '') {
      const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
      page.setDefaultTimeout(15000);
      const errors = [];
      // (but the headless GPU's remarks on the image viewer's difference)
      page.on('console', m => { if (['error', 'warning'].includes(m.type()) && !/GL Driver Message/.test(m.text())) errors.push(m.text()); });
      page.on('pageerror', e => errors.push(String(e)));
      await page.goto(`${HOST}/host.html?tool=${tool}&theme=${theme}&args=${encodeURIComponent(JSON.stringify(args))}${query}`);
      await page.waitForFunction(() => window.events?.some(e => e.type === 'result-sent'), null);
      await page.waitForTimeout(500);
      const events = () => page.evaluate(() => window.events);
      const calls = async () => (await events()).filter(e => e.type === 'tools/call').map(e => [e.name, e.arguments]);
      // what the app last told the model, once the person stopped moving
      const looking = async () => { await page.waitForTimeout(600); return (await events()).filter(e => e.type === 'model-context').at(-1)?.content?.[0]?.text; };
      return { page, frame: page.frames()[1], errors, events, calls, looking };
    }
    await checks({ open, fake });
    console.log('OK');
  } catch (e) {
    console.error(e);
    process.exitCode = 1;
  } finally {
    await browser?.close();
  }
};
exports.HOST = HOST;
exports.NEW = 'a1b2c3d4' + '0'.repeat(32);
