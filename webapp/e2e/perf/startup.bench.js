// How long pages take to show from a link, over a network: first visits, and visits with the app in the browser's cache.
//   npm run build && npm run bench -- startup
// The other benchmarks' requests are answered in the browser, instantly: they don't see files that wait for each other.
// Here a small server does what nginx does (gzip, HTTP/1.1: 6 requests at a time), and Chromium slows its network down.
// Prints medians. `ready`: ms until the page shows its content, timed in the page at each frame (Playwright's waitFor
// looks less and less often: it rounds up by up to 500 ms). `again`: the same for the second visit.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import zlib from 'node:zlib';
import { test } from '@playwright/test';
import { make_api, project } from './fixtures';

const build = path.resolve(process.env.BENCH_BUILD_DIR ?? 'build');
const repeats = Number(process.env.BENCH_REPEATS ?? 3);
const api_ms = 40;
const networks = { 'office, 50 Mb/s 20 ms': [50, 20], 'VPN, 10 Mb/s 80 ms': [10, 80] };
// a text of the page's content
const pages = {
  home: ['/', 'Alice'],
  project: [`/${project}`, 'Commit c0000'],
  commits: [`/${project}/commits`, 'Commit c0000'],
  commit: [`/${project}/commit/c0000?reference=c0001&selected_views=summary`, 'psnr'],
};

const api = {
  ...make_api({ nb_outputs: 200, nb_commits: 100 }),
  // someone ran a batch in the project, not this user
  '/api/v1/batches': params => params.get('scope') === 'mine' ? [] : [{ id: 1, label: 'tuning', data: {} }],
};
const api_keys = Object.keys(api).sort((a, b) => b.length - a.length);
const types = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.json': 'application/json', '.png': 'image/png' };
const zipped = new Map();

const answer = (request, response) => {
  const { pathname, searchParams } = new URL(request.url, 'http://localhost');
  if (pathname.startsWith('/api/')) {
    const key = api_keys.find(k => pathname.startsWith(k));
    let data = typeof api[key] === 'function' ? api[key](searchParams) : api[key] ?? {};
    if (key === '/api/v1/commits' && searchParams.has('limit')) {
      const offset = Number(searchParams.get('offset') ?? 0);
      data = data.slice(offset, offset + Number(searchParams.get('limit')));
    }
    setTimeout(() => {
      response.writeHead(200, { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' });
      response.end(zlib.gzipSync(JSON.stringify(data)));
    }, api_ms);
    return;
  }
  const is_asset = pathname.startsWith('/assets/');
  const asked = path.join(build, pathname);
  const file = fs.statSync(asked, { throwIfNoEntry: false })?.isFile() ? asked : is_asset ? null : path.join(build, 'index.html');
  if (!file) return response.writeHead(404).end();
  if (!zipped.has(file)) zipped.set(file, zlib.gzipSync(fs.readFileSync(file), { level: 9 }));
  response.writeHead(200, {
    'Content-Type': types[path.extname(file)] ?? 'application/octet-stream', 'Content-Encoding': 'gzip',
    'Cache-Control': is_asset ? 'public, max-age=31536000, immutable' : 'no-cache',
  });
  response.end(zipped.get(file));
};

const results = {};
let server;
test.beforeAll(async () => {
  server = http.createServer(answer).listen(0);
  await new Promise(resolve => server.once('listening', resolve));
});
test.afterAll(() => {
  server.closeAllConnections();
  server.close();
  console.table(results);
});

const visit = async (page, cdp, url) => {
  let requests = 0, bytes = 0;
  const count = ({ encodedDataLength }) => { requests += 1; bytes += encodedDataLength; };
  cdp.on('Network.loadingFinished', count);
  await page.goto(`http://localhost:${server.address().port}${url}`, { waitUntil: 'commit' });
  await page.waitForFunction(() => window.__ready, null, { timeout: 20_000 });
  cdp.off('Network.loadingFinished', count);
  return { ready: await page.evaluate(() => window.__ready), requests, kB: bytes / 1000 };
};

for (const [network, [megabits, latency]] of Object.entries(networks)) {
  for (const [name, [url, content]] of Object.entries(pages)) {
    test(`${name}: ${network}`, async ({ browser }) => {
      test.setTimeout(5 * 60_000);
      const runs = [];
      for (let i = 0; i < repeats; i++) {
        const context = await browser.newContext();
        const page = await context.newPage();
        await page.addInitScript(content => {
          localStorage.setItem('qaboard.release-notes.last-seen', '2999-01-01');
          const look = () => {
            if (document.getElementById('root')?.textContent.includes(content)) window.__ready = performance.now();
            else requestAnimationFrame(look);
          };
          look();
        }, content);
        const cdp = await context.newCDPSession(page);
        await cdp.send('Network.enable');
        const throughput = megabits * 1e6 / 8;
        await cdp.send('Network.emulateNetworkConditions', { offline: false, latency, downloadThroughput: throughput, uploadThroughput: throughput });
        const first = await visit(page, cdp, url);
        // the app saves what it keeps for the next visit at most once a second (queryClient.js)
        await page.waitForTimeout(1200);
        const second = await visit(page, cdp, url);
        runs.push({ ...first, again: second.ready });
        await context.close();
      }
      const median = key => Math.round(runs.map(run => run[key]).sort((a, b) => a - b)[Math.floor(runs.length / 2)]);
      results[`${name}: ${network}`] = Object.fromEntries(Object.keys(runs[0]).map(key => [key, median(key)]));
    });
  }
}
