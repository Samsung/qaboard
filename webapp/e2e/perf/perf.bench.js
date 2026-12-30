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
import { info, tile } from '../fixtures/iiif';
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

// A commit whose runs have an image, on inputs with 3 sets of 10 annotations each
const image_size = { width: 512, height: 384, pixel: (x, y) => [x >> 1, y >> 1, 128] };
const with_images = commit => {
  const copy = structuredClone(commit);
  copy.data.qatools_config.outputs.visualizations = [{ name: 'Output', path: 'image.png' }];
  for (const run of Object.values(copy.batches.default.outputs)) run.test_input_public_id = `input${run.id}`.padEnd(16, 'x');
  return copy;
};
const image_commits = Object.fromEntries(['c0000', 'c0001'].map(id => [id, with_images(api[`/api/v1/commit/${id}`])]));
const sets = [1, 2, 3].map(id => ({ id, public_id: `set${id}`.padEnd(16, 'x'), name: ['truth/objects', 'noise/flat', 'review'][id - 1], color_index: id, created_by: { id: 2, user_name: 'bob' } }));
const annotations = sets.flatMap(set => Array.from({ length: 10 }, (_, i) => ({
  id: 100 * set.id + i, set_id: set.id, labels: ['car'], version: 1,
  region: { type: 'bbox', x: 45 * i + 5, y: 80 * set.id, w: 40, h: 30, image_width: 512, image_height: 384 },
})));
const images_page = async (page, { annotated, turn_on }) => {
  const cdp = await setup(page);
  await page.route(url => /^\/api\/v1\/commit\/c000[01]$/.test(url.pathname), route => route.fulfill({ json: image_commits[new URL(route.request().url()).pathname.slice(-5)] }));
  const inputs = annotated ? Object.values(image_commits.c0000.batches.default.outputs).map(run => run.test_input_public_id) : [];
  await page.route('**/api/v1/inputs/annotated*', route => route.fulfill({ json: { inputs } }));
  await page.route('**/api/v1/inputs/*/annotations*', route => route.fulfill({ json: { sets, annotations, image_width: 512, image_height: 384 } }));
  await page.route('**/s/**/manifest.outputs.json', route => route.fulfill({ json: { 'image.png': { st_size: 1000, md5: route.request().url() } } }));
  await page.route('**/iiif/2/**', route => {
    const [identifier, ...request] = new URL(route.request().url()).pathname.replace(/^\/iiif\/2\//, '').split('/');
    if (request.join('/') === 'info.json') return route.fulfill({ json: info(identifier, image_size) });
    return route.fulfill({ body: tile(request.join('/'), image_size), contentType: 'image/png' });
  });
  const load = async () => {
    await page.goto(`/${project}/commit/c0000?reference=c0001&selected_views=visualizations`);
    // people scrolled to these cards
    await page.locator('.output-card .openseadragon-container').first().waitFor({ timeout: 60_000 });
    for (let i = 0; i < 10; i++) {
      await page.locator('.output-card[data-run]').nth(i).scrollIntoViewIfNeeded();
      await page.locator('.output-card[data-run]').nth(i).locator('.openseadragon-container').first().waitFor({ timeout: 60_000 });
    }
  };
  if (!turn_on) {
    await page.goto('/');
    return measure(page, cdp, load);
  }
  await load();
  const card = page.locator('.output-card[data-run]').nth(9);
  await card.getByRole('button', { name: /^Layers/ }).click();
  const viewers = await page.locator('.qiv').count();
  const result = await measure(page, cdp, async () => {
    await card.getByRole('checkbox', { name: /^truth\/objects/ }).click();
    // in all of them
    await page.waitForFunction(viewers => [...document.querySelectorAll('.qiv')].filter(viewer => viewer.querySelector('.qiv-outline-line')).length >= viewers, viewers, { timeout: 30_000 });
  });
  return { ...result, viewers };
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
  // images with the annotations of their inputs: one click, for all the runs. The viewers people scrolled to draw it, the page doesn't
  // render. Before it: what the images cost, without and with annotations
  'images: load a page of them': page => images_page(page, { annotated: false, turn_on: false }),
  'images: load, inputs with annotations': page => images_page(page, { annotated: true, turn_on: false }),
  'images: turn on a set of annotations': page => images_page(page, { annotated: true, turn_on: true }),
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
