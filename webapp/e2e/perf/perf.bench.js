// Performance benchmark: the production build against a large mocked API.
//   npm run build && npm run bench
// Prints a table of medians, and writes them as JSON to $BENCH_OUT if set.
// Each scenario runs in a fresh page. Times are wall-clock milliseconds, "blocking" is the
// main-thread time spent in tasks above 50ms (the Total Blocking Time definition), "script" is
// the time spent running JavaScript (Chrome's ScriptDuration), "cpu" the main thread's busy time (ThreadTime):
// on a busy machine it varies much less than wall-clock times. "renders": how many components rendered.
import fs from 'node:fs';
import { performance } from 'node:perf_hooks';
import { test } from '@playwright/test';
import { countRenders } from './countRenders';
import { make_api, project } from './fixtures';

const nb_outputs = Number(process.env.BENCH_OUTPUTS ?? 1000);
const nb_commits = Number(process.env.BENCH_COMMITS ?? 300);
const repeats = Number(process.env.BENCH_REPEATS ?? 3);
const api = make_api({ nb_outputs, nb_commits });
const api_keys = Object.keys(api).sort((a, b) => b.length - a.length);
const results = {};

const setup = async page => {
  await page.route('**/api/**', route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const key = api_keys.find(k => pathname.startsWith(k));
    // lists of commits come in pages, like the server's
    if (key === '/api/v1/commits' && searchParams.has('limit')) {
      const limit = Number(searchParams.get('limit'));
      const offset = Number(searchParams.get('offset') ?? 0);
      const has_more = offset + limit < api[key].length;
      return route.fulfill({ json: api[key].slice(offset, offset + limit), headers: { 'X-Has-More': String(has_more) } });
    }
    return route.fulfill({ json: key ? api[key] : {} });
  });
  // the output files cards fetch (manifests...)
  await page.route('**/s/**', route => route.fulfill({ json: {} }));
  await page.addInitScript(countRenders);
  await page.addInitScript(() => {
    // the "What's new" dialog would steal the focus
    localStorage.setItem('qaboard.release-notes.last-seen', '2999-01-01');
    window.__long_tasks = [];
    new PerformanceObserver(list => window.__long_tasks.push(...list.getEntries().map(e => ({ start: e.startTime, duration: e.duration }))))
      .observe({ type: 'longtask', buffered: true });
  });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  return cdp;
};

const metrics = async cdp => Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(m => [m.name, m.value]));

// Waits until nothing rendered and the main thread had no long task for `quiet` ms (at most 60s)
const settle = async (page, quiet = 1000) => {
  await page.waitForFunction(quiet => {
    const last = window.__long_tasks.at(-1);
    const last_end = last ? last.start + last.duration : 0;
    return performance.now() - Math.max(last_end, window.__rendered_at) > quiet;
  }, quiet, { polling: 100, timeout: 60_000 }).catch(() => console.warn('the page did not settle'));
};

const measure = async (page, cdp, action) => {
  await settle(page, 500);
  const before = await metrics(cdp);
  // after a navigation, the page has a new document, with its own clock and long tasks
  const page_t0 = await page.evaluate(() => { window.__same_document = true; window.__renders = 0; return performance.now() });
  const t0 = performance.now();
  await action();
  const time = performance.now() - t0;
  await settle(page);
  const after = await metrics(cdp);
  const blocking = await page.evaluate(page_t0 => {
    const since = window.__same_document ? page_t0 : 0;
    return window.__long_tasks.filter(t => t.start >= since).reduce((s, t) => s + Math.max(0, t.duration - 50), 0);
  }, page_t0);
  return {
    time: Math.round(time),
    blocking: Math.round(blocking),
    script: Math.round((after.ScriptDuration - before.ScriptDuration) * 1000),
    cpu: Math.round((after.ThreadTime - before.ThreadTime) * 1000),
    renders: await page.evaluate(() => window.__renders),
    heap_mb: Math.round(after.JSHeapUsedSize / 1e6),
  };
};

const scenarios = {
  'commits list: load': async page => {
    const cdp = await setup(page);
    await page.goto('/');
    return measure(page, cdp, async () => {
      await page.goto(`/${project}/commits`);
      await page.getByText('Commit c0000').first().waitFor({ timeout: 60_000 });
    });
  },
  'commits list: scroll to the end': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commits`);
    await page.getByText('Commit c0000').first().waitFor({ timeout: 60_000 });
    return measure(page, cdp, async () => {
      // pages load as the end of the list comes into view
      while (!await page.getByText(`Commit c${String(nb_commits - 1).padStart(4, '0')}`).count()) {
        await page.mouse.wheel(0, 5000);
        await page.waitForTimeout(50);
      }
    });
  },
  'commit page: load summary': async page => {
    const cdp = await setup(page);
    await page.goto('/');
    return measure(page, cdp, async () => {
      await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=summary`);
      await page.getByText('Summary').first().waitFor({ timeout: 60_000 });
      await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    });
  },
  'commit page: type a filter': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=summary`);
    await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    // the fixed navbars overlap: focus without clicking
    const filter = page.locator('#filter-new-input');
    await filter.focus();
    const typed = 'scene_01';
    let value;
    const result = await measure(page, cdp, async () => {
      await page.keyboard.type(typed, { delay: 30 });
      // the old app lost keystrokes when it was busy
      await page.waitForFunction(typed => document.querySelector('#filter-new-input')?.value === typed, typed, { timeout: 30_000 }).catch(() => {});
      value = await filter.inputValue();
    });
    return { ...result, lost_keys: typed.length - value.length };
  },
  'commit page: open the visualizations': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=summary`);
    await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    return measure(page, cdp, async () => {
      await page.getByText('Visualizations').first().click();
      await page.locator('.output-card').nth(10).waitFor({ timeout: 60_000 });
    });
  },
  // with several references, "r" compares with the next one: we fetch it, then match its runs with the new ones
  'commit page: switch references': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commit/c0000?reference=c0001&compare=c0002&selected_views=summary`);
    await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    // the header's row of the reference compared is the baseline, and the Summary compares with it
    const shows = async id => {
      await page.getByRole('button', { name: `${id} is the baseline` }).waitFor({ timeout: 60_000 });
      await page.getByText(new RegExp(`the change vs .*${id}, the baseline`)).waitFor({ timeout: 60_000 });
    };
    const first = await measure(page, cdp, async () => {
      await page.keyboard.press('r');
      await shows('c0002');
      await page.waitForFunction(() => new URLSearchParams(location.search).get('reference') === 'c0002');
    });
    // back to a reference we've seen: it's cached
    const back = await measure(page, cdp, async () => {
      await page.keyboard.press('r');
      await shows('c0001');
    });
    return { ...first, back_time: back.time, back_blocking: back.blocking };
  },
  'commit page: open the metrics table': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=summary`);
    await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    return measure(page, cdp, async () => {
      await page.getByRole('radio', { name: 'Table', exact: true }).click();
      // the table's first rows
      await page.locator(':has(> * > h2:text-is("Metrics")) tbody tr').nth(10).waitFor({ timeout: 60_000 });
    });
  },
  'commit page: next runs (j)': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=visualizations`);
    await page.locator('.output-card').nth(10).waitFor({ timeout: 60_000 });
    return measure(page, cdp, async () => {
      for (let i = 0; i < 3; i++) {
        const before = page.url();
        await page.keyboard.press('j');
        // the URL has it once people pause
        await page.waitForURL(url => url.href !== before);
      }
    });
  },
  'commits list: search': async page => {
    const cdp = await setup(page);
    await page.goto(`/${project}/commits`);
    await page.getByText('Commit c0000').first().waitFor({ timeout: 60_000 });
    await page.getByPlaceholder(/search|filter/i).first().focus();
    return measure(page, cdp, () => page.keyboard.type('Commit', { delay: 120 }));
  },
  'commit page: refresh, one run changed': async page => {
    const cdp = await setup(page);
    const commit = structuredClone(api['/api/v1/commit/c0000']);
    commit.batches.default.pending_outputs = 1;
    const run = Object.values(commit.batches.default.outputs)[3];
    let fetched = 0;
    await page.route(url => url.pathname === '/api/v1/commit/c0000', route => {
      fetched += 1;
      run.metrics.psnr = fetched;
      return route.fulfill({ json: commit });
    });
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=visualizations`);
    await page.locator('.output-card').nth(10).waitFor({ timeout: 60_000 });
    // once the commit is stale (staleTime), reconnecting refreshes it
    await page.waitForTimeout(10_500);
    return measure(page, cdp, async () => {
      const before = fetched;
      await page.context().setOffline(true);
      await page.context().setOffline(false);
      for (let i = 0; fetched === before && i < 600; i++)
        await page.waitForTimeout(50);
    });
  },
  // While runs wait, the page refreshes the commit. When nothing changed, the server answers 304 to its ETag
  // (builds that don't send it back get everything again)
  'commit page: refresh, nothing changed': async page => {
    const cdp = await setup(page);
    const commit = api['/api/v1/commit/c0000'];
    const body = JSON.stringify({ ...commit, batches: { ...commit.batches, default: { ...commit.batches.default, pending_outputs: 1 } } });
    const etag = 'W/"bench"';
    let fetched = 0;
    await page.route(url => url.pathname === '/api/v1/commit/c0000', route => {
      fetched += 1;
      if (route.request().headers()['if-none-match'] === etag)
        return route.fulfill({ status: 304, headers: { ETag: etag } });
      return route.fulfill({ body, contentType: 'application/json', headers: { ETag: etag } });
    });
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=summary`);
    await page.getByText(/^psnr/i).first().waitFor({ timeout: 60_000 });
    // once the commit is stale (staleTime), reconnecting refreshes it
    await page.waitForTimeout(10_500);
    return measure(page, cdp, async () => {
      const before = fetched;
      await page.context().setOffline(true);
      await page.context().setOffline(false);
      for (let i = 0; fetched === before && i < 600; i++)
        await page.waitForTimeout(50);
    });
  },
};

for (const [name, run] of Object.entries(scenarios)) {
  test(name, async ({ browser }) => {
    test.setTimeout(10 * 60_000);
    const runs = [];
    for (let i = 0; i < repeats; i++) {
      const context = await browser.newContext();
      const page = await context.newPage();
      runs.push(await run(page));
      await context.close();
    }
    const median = key => runs.map(r => r[key]).sort((a, b) => a - b)[Math.floor(runs.length / 2)];
    results[name] = Object.fromEntries(Object.keys(runs[0]).map(k => [k, median(k)]));
  });
}

test.afterAll(() => {
  console.table(results);
  if (process.env.BENCH_OUT)
    fs.writeFileSync(process.env.BENCH_OUT, JSON.stringify({ nb_outputs, nb_commits, repeats, results }, null, 2));
});
