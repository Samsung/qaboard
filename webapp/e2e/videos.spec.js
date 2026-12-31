// The video viewer on the commit page, with real videos, against a mocked API.
// The fixtures are AV1: Playwright's Chromium can't decode H.264.
import { readFileSync } from 'node:fs';
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const qatools_config = { outputs: { visualizations: [{ name: 'Camera', path: 'video.mp4' }] } };

const output = (id, hexsha) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false,
  created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
  test_input_database: '/mnt/database', test_input_path: 'videos/A.mp4', test_input_metadata: {},
});
// the batches need different ids, else the runs are compared with themselves
const commit = (hexsha, batch_id, message) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config },
  batches: { default: {
    id: batch_id, label: 'default', data: {},
    valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, hexsha) },
  } },
});

// Longest matching prefix wins
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commit/new': commit('new', 1, 'New'),
  '/api/v1/commit/ref': commit('ref', 2, 'Reference'),
};

const videos = {
  new: readFileSync(new URL('./fixtures/video-new.mp4', import.meta.url)),
  ref: readFileSync(new URL('./fixtures/video-reference.mp4', import.meta.url)),
};

// Like nginx: with range requests, browsers can seek without downloading everything
const serveVideo = (route, video) => {
  const range = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range ?? '');
  if (!range) return route.fulfill({ body: video, contentType: 'video/mp4', headers: { 'Accept-Ranges': 'bytes' } });
  const start = Number(range[1]);
  const end = range[2] ? Math.min(Number(range[2]), video.length - 1) : video.length - 1;
  return route.fulfill({
    status: 206,
    body: video.subarray(start, end + 1),
    contentType: 'video/mp4',
    headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${video.length}` },
  });
};

// server: { [pathname]: route => ... }, e.g. the video endpoints
const setup = async (page, { manifests, server = {} }) => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    if (server[pathname]) return server[pathname](route);
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  // the runs' files
  await page.route('**/s/**', route => {
    const { pathname } = new URL(route.request().url());
    const hexsha = pathname.split('/')[4];
    if (pathname.endsWith('/manifest.outputs.json')) return route.fulfill({ json: manifests[hexsha] ?? {} });
    if (pathname.endsWith('/video.mp4') && videos[hexsha]) return serveVideo(route, videos[hexsha]);
    return route.fulfill({ json: {} });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=output-list`);
};

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

const loaded = video => expect.poll(() => video.evaluate(v => v.readyState)).toBeGreaterThanOrEqual(2);
const times = page => page.locator('video').evaluateAll(videos => videos.map(v => Math.round(v.currentTime * 1000) / 1000));

test('compares videos frame by frame, in sync', async ({ page }) => {
  await setup(page, { manifests: {
    new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } },
    ref: { 'video.mp4': { st_size: videos.ref.length, md5: 'ref' } },
  } });
  const video_new = page.getByLabel('New video');
  const video_ref = page.getByLabel('Reference video');
  await loaded(video_new);
  await loaded(video_ref);
  const frame = page.getByLabel('Frame', { exact: true });
  await expect(frame).toHaveText('frame ?');

  // the frame rate is found when we step through frames
  const stage = page.locator('.video-stage');
  await stage.hover();
  await page.keyboard.press('ArrowRight');
  await expect(frame).toHaveText('frame 1 / 100');
  for (let i = 0; i < 10; i++) await page.keyboard.press('ArrowRight');
  await expect(frame).toHaveText('frame 11 / 100');
  await expect.poll(() => times(page)).toEqual([0.46, 0.46]);

  // play and pause: both show the same frame
  await page.getByRole('button', { name: 'Play', exact: true }).click();
  await expect.poll(() => times(page)).not.toEqual([0.46, 0.46]);
  await page.waitForTimeout(500);
  await stage.hover();
  await page.keyboard.press(' ');
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible();
  await expect.poll(async () => {
    const [t_new, t_ref] = await times(page);
    return t_new > 0.8 && t_new === t_ref;
  }).toBe(true);

  // wipe: drag the divider
  await page.getByRole('radio', { name: 'Wipe' }).click();
  const divider = page.locator('.video-wipe');
  await expect(divider).toBeVisible();
  await stage.scrollIntoViewIfNeeded();
  const box = await stage.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.75, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();
  const divider_box = await divider.boundingBox();
  expect(divider_box.x - box.x).toBeCloseTo(box.width * 0.75, -1);

  // zoom on the box drawn only in the new video
  const zoom = async () => parseInt(await page.locator('.video-zoom').textContent());
  const fit = await zoom();
  await page.mouse.move(box.x + box.width * 0.72, box.y + box.height * 0.72);
  for (let i = 0; i < 4; i++) await page.mouse.wheel(0, -200);
  await expect.poll(zoom).toBeGreaterThan(3 * fit);
  await expect(page.getByLabel('Pixel', { exact: true })).toHaveText(/x 2[0-5]\d y 1[2-4]\d/);
  await page.keyboard.press('0');

  // the difference shows the box drawn only in the new video
  await page.getByRole('radio', { name: 'Difference' }).click();
  await page.getByLabel('How to compute the difference').selectOption('absolute');
  await expect.poll(() => page.locator('.video-stage canvas[aria-label="Difference"]').evaluate(canvas => {
    const copy = document.createElement('canvas');
    copy.width = canvas.width;
    copy.height = canvas.height;
    const context = copy.getContext('2d');
    context.drawImage(canvas, 0, 0);
    const brightest = (x, y, w, h) => Math.max(...context.getImageData(x, y, w, h).data.filter((_, i) => i % 4 !== 3));
    return [canvas.width, brightest(210, 115, 40, 30) > 100, brightest(10, 10, 60, 60) < 40];
  })).toEqual([320, true, true]);
});

test('plays a video without reference', async ({ page }) => {
  // it used to throw "pause is not a function"
  await setup(page, { manifests: {
    new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } },
    ref: {},
  } });
  const video = page.getByLabel('New video');
  await loaded(video);
  await expect(page.getByLabel('Reference video')).toHaveCount(0);
  await expect(page.getByRole('radiogroup', { name: 'Comparison' })).toHaveCount(0);
  // the play button on the video, then space
  await page.getByRole('button', { name: 'Play the videos' }).click();
  await expect.poll(() => video.evaluate(v => v.paused)).toBe(false);
  await expect(page.getByRole('button', { name: 'Play the videos' })).toHaveCount(0);
  await page.locator('.video-stage').hover();
  await page.keyboard.press(' ');
  await expect.poll(() => video.evaluate(v => v.paused)).toBe(true);
  // a click pins a pixel, and doesn't play
  await page.locator('.video-stage').click();
  await expect(page.locator('.qiv-pin-chip')).toBeVisible();
  await expect.poll(() => video.evaluate(v => v.paused)).toBe(true);
});

test('stops playing when a filter leaves its run out', async ({ page }) => {
  await setup(page, { manifests: { new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } }, ref: {} } });
  const video = page.locator('video');
  await loaded(video);
  // else the short video may end by itself before
  await page.getByRole('button', { name: 'Play the videos' }).click();
  await expect.poll(() => video.evaluate(v => v.paused)).toBe(false);
  await video.evaluate(v => { v.playbackRate = 0.1; });
  await page.getByRole('textbox', { name: 'Filter runs', exact: true }).fill('nothing like it');
  await expect(page.getByRole('heading', { name: /^No run matches/ })).toBeVisible();
  await expect.poll(() => video.evaluate(v => v.paused)).toBe(true);
  expect(await video.evaluate(v => v.ended)).toBe(false);
});

// What the server reads from the fixtures (backend/videos.py)
const fixtureInfo = {
  container: 'mov,mp4,m4a,3gp,3g2,mj2', codec: 'av1', profile: 'Main', pix_fmt: 'yuv420p', bit_depth: 8,
  chroma_subsampling: '4:2:0', channels: ['Y', 'Cb', 'Cr'], color_range: 'limited', color_matrix: null,
  width: 320, height: 180, fps: 25, variable_frame_rate: false, duration: 4, frame_count: 100, bit_rate: 22000,
  keyframes: [0, 25, 50, 75], lossless: null, audio: [], times: Array.from({ length: 100 }, (_, i) => i / 25),
};

test('says which frames show, their decoded values, and where the videos differ', async ({ page }) => {
  const frames = Array.from({ length: 100 }, (_, i) => ({
    time: i / 25, ref: i, type: i % 25 ? 'P' : 'I', ref_type: i % 25 ? 'P' : 'I', psnr: 33, mad: 0.5, max: i === 74 ? 141 : 129, changed: 0.03,
    value: (i === 74 ? 141 : 129) / 255, regions: [{ x: 200, y: 100, w: 80, h: 60, value: 0.5, diff: 1 }],
  }));
  const pixels = [];
  await setup(page, {
    manifests: {
      new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } },
      ref: { 'video.mp4': { st_size: videos.ref.length, md5: 'ref' } },
    },
    server: {
      '/api/v1/output/video/info': route => route.fulfill({ json: fixtureInfo }),
      '/api/v1/output/video/pixels': route => {
        const params = new URL(route.request().url()).searchParams;
        pixels.push(Object.fromEntries(params));
        const [w, h] = [Number(params.get('w')), Number(params.get('h'))];
        return route.fulfill({
          body: Buffer.alloc(w * h * 3, Buffer.from([77, 128, 131])),
          contentType: 'application/octet-stream',
          headers: { 'X-Pixels-Dtype': 'uint8', 'X-Pixels-Shape': `${h},${w},3`, 'X-Pixels-Mode': 'Y Cb Cr, 8-bit' },
        });
      },
      '/api/v1/output/video/diff': route => route.fulfill({ json: {
        frames, compared: 100, complete: true, reason: null, width: 320, height: 180, max_value: 255,
        regions: [{ x: 200, y: 100, w: 80, h: 60, value: 141 / 255, diff: 1, frame: 74, start: 70, end: 78 }],
      } }),
    },
  });
  await loaded(page.getByLabel('New video'));
  await loaded(page.getByLabel('Reference video'));
  const frame = page.getByLabel('Frame', { exact: true });
  // numbered from the file's timestamps, right away
  await expect(frame).toHaveText('frame 0 / 100');

  // paused, the browser tells which frame it presents: they're the file's
  const stage = page.locator('.video-stage');
  await stage.hover();
  for (let i = 0; i < 11; i++) await page.keyboard.press('ArrowRight');
  await expect(frame).toHaveText('frame 11 / 100');
  await expect(frame).toHaveAttribute('data-frames', 'exact');
  // nothing to warn about
  await expect(page.getByLabel('Frames shown')).toHaveCount(0);

  // the decoded values of the pixel under the pointer, of that very frame
  const box = await stage.boundingBox();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.5);
  await expect(page.locator('.qiv-readout')).toContainText('decoded 77 128 131');
  expect(pixels.some(p => p.frame === '11' && p.video_url.endsWith('/output/video.mp4'))).toBe(true);

  // a click pins the pixel, like in the image viewer: its values stay while the mouse moves, and the video doesn't play
  const readout = page.locator('.qiv-readout');
  await page.mouse.click(box.x + box.width * 0.1, box.y + box.height * 0.2);
  await expect(page.locator('.qiv-pin-chip')).toBeVisible();
  const pinned = (await readout.textContent()).match(/x \d+ y \d+/)[0];
  await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.8, { steps: 5 });
  await expect(readout).toContainText(pinned);
  await expect(frame).toHaveText('frame 11 / 100');
  await page.keyboard.press('Escape');
  await expect(page.locator('.qiv-pin-chip')).toHaveCount(0);
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.5);
  await expect(readout).not.toContainText(pinned);

  // zoomed in as far as it goes, the three values are written on each pixel. They used not to fit: only the grid showed
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height * 0.5);
  for (let i = 0; i < 30; i++) await page.mouse.wheel(0, -400);
  await expect(page.locator('.qiv-values-badge').first()).toContainText('Y Cb Cr, 8-bit');
  // the grid's lines are translucent, the digits aren't
  const digits = () => page.locator('.video-pixel-values').evaluateAll(canvases => canvases.map(canvas => {
    const { data } = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height);
    return data.filter((value, i) => i % 4 === 3 && value > 230).length > 1000;
  }));
  await expect.poll(digits).toEqual([true, true]);
  // on their pixels: the video's box isn't rounded to whole pixels, which the zoom would magnify
  expect(await page.locator('video').evaluateAll(videos => videos.map(v => [v.offsetWidth, v.offsetHeight]))).toEqual([[320, 180], [320, 180]]);
  await page.keyboard.press('0');

  // what's in the files
  await page.getByRole('button', { name: "What's in the files" }).click();
  await expect(page.locator('.video-info')).toContainText('av1 (Main)');
  await expect(page.getByText(/Chroma 4:2:0/)).toBeVisible();
  await page.keyboard.press('Escape');

  // where they differ: frame by frame, then where and when
  await page.getByRole('button', { name: 'Differences' }).click();
  await expect(page.getByText(/Differ in 100 of 100 frames · most at frame 74/)).toBeVisible();
  await expect(page.locator('.video-difference-strip')).toBeVisible();
  await page.getByRole('button', { name: 'Regions of interest' }).click();
  await page.getByText('Differences, whole video').click();
  // it says when: a period, and how long
  await expect(page.getByText(/#1 · diff 55% · frames 70–78 \(0\.4 s\)/).first()).toBeVisible();
  await expect(page.locator('.video-region-outline').first()).toBeVisible();
  // it loops on these frames, with a bit of the video around them, from a keyframe
  await expect(page.getByRole('slider', { name: 'Start of the loop' })).toHaveAttribute('aria-valuenow', '50');
  await expect(page.getByRole('slider', { name: 'End of the loop' })).toHaveAttribute('aria-valuenow', '86');
  const seen = await page.getByLabel('New video').evaluate(async video => {
    const all = [];
    while (all.length < 400 && all.filter((time, i) => i > 0 && time < all[i - 1] - 0.5).length < 2) {
      all.push(video.currentTime);
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    return { restarts: all.filter((time, i) => i > 0 && time < all[i - 1] - 0.5).length, from: Math.min(...all), to: Math.max(...all) };
  });
  expect(seen.restarts).toBe(2);
  expect(seen.from).toBeGreaterThan(1.99);
  expect(seen.to).toBeLessThan(3.6);
  // or pauses on the frame where it differs most
  await page.getByRole('radio', { name: 'Worst frame' }).click();
  await expect(frame).toHaveText('frame 74 / 100');
  await expect(frame).toHaveAttribute('data-frames', 'exact');
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible();
});

test('numbers the frames like the project does, and goes to the one clicked on a plot', async ({ page }) => {
  const config = { outputs: { visualizations: [
    { name: 'Camera', path: 'video.mp4', frame_step: 2 },
    { name: 'Quality', path: 'psnr.plotly.json' },
  ] } };
  // a clip cut from a recording, whose plot counts the recording's frames
  const cut = data => {
    const copy = structuredClone(data);
    copy.data.qatools_config = config;
    for (const run of Object.values(copy.batches.default.outputs)) run.configurations = ['base', { view: { videos: { first_frame: 1200 } } }];
    return copy;
  };
  const numbers = Array.from({ length: 100 }, (_, i) => 1200 + 2 * i);
  const psnr = { data: [{ type: 'scatter', mode: 'lines+markers', name: 'PSNR', x: numbers, y: numbers.map((_, i) => 30 + (i % 7)) }],
    layout: { height: 300, hovermode: 'closest', xaxis: { title: { text: 'Frame' } }, yaxis: { title: { text: 'PSNR' } } } };
  const manifest = hexsha => ({
    'video.mp4': { st_size: videos[hexsha].length, md5: hexsha },
    'psnr.plotly.json': { st_size: 1000, md5: `psnr-${hexsha}` },
  });
  await setup(page, {
    manifests: { new: manifest('new'), ref: manifest('ref') },
    server: {
      '/api/v1/project': route => route.fulfill({ json: { qatools_config: config } }),
      '/api/v1/commit/new': route => route.fulfill({ json: cut(commit('new', 1, 'New')) }),
      '/api/v1/commit/ref': route => route.fulfill({ json: cut(commit('ref', 2, 'Reference')) }),
      '/api/v1/output/video/info': route => route.fulfill({ json: fixtureInfo }),
    },
  });
  // after setup's routes: the last one wins
  await page.route('**/psnr.plotly.json*', route => route.fulfill({ json: psnr }));
  await loaded(page.getByLabel('New video'));
  await loaded(page.getByLabel('Reference video'));
  const frame = page.getByLabel('Frame', { exact: true });
  await expect(frame).toHaveText('frame 1200 in 1200–1398');

  // type a number
  await page.locator('.video-stage').hover();
  await page.keyboard.press('g');
  await page.getByLabel('Go to frame').fill('1242');
  await page.keyboard.press('Enter');
  await expect(frame).toHaveText('frame 1242 in 1200–1398');
  await expect(frame).toHaveAttribute('data-frames', 'exact');
  expect((await times(page)).every(time => Math.abs(time - 21.5 / 25) < 0.021)).toBe(true);

  // click a point of the plot
  const plot = page.locator('.js-plotly-plot').first();
  await plot.scrollIntoViewIfNeeded();
  await expect(page.getByText('Click a point to show its frame in the video.')).toBeVisible();
  const click = async i => {
    const at = await plot.evaluate((gd, index) => {
      const { xaxis, yaxis } = gd._fullLayout;
      const { left, top } = gd.getBoundingClientRect();
      return { x: left + xaxis._offset + xaxis.d2p(1200 + 2 * index), y: top + yaxis._offset + yaxis.d2p(30 + (index % 7)) };
    }, i);
    await page.mouse.move(at.x, at.y, { steps: 3 });
    // Plotly finds the point under the mouse at most every 50 ms, and a click is on the last one it found
    await expect(plot.locator('.hoverlayer .hovertext')).toContainText(`(${1200 + 2 * i}`);
    await page.mouse.click(at.x, at.y);
  };
  await click(60);
  await expect(frame).toHaveText('frame 1320 in 1200–1398');
  await expect.poll(() => plot.evaluate(gd => gd.layout.shapes?.map(shape => shape.x0))).toEqual([1320]);
  // the page's link opens on it
  await expect(page).toHaveURL(/1320/);
  await page.reload();
  await expect(frame).toHaveText('frame 1320 in 1200–1398');
});

test('highlights the values picked on the histogram', async ({ page }) => {
  await setup(page, { manifests: {
    new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } },
    ref: { 'video.mp4': { st_size: videos.ref.length, md5: 'ref' } },
  } });
  await loaded(page.getByLabel('New video'));
  await loaded(page.getByLabel('Reference video'));
  await page.getByRole('button', { name: 'Histogram of the frames' }).click();
  const plot = page.locator('.qiv-histogram-plot');
  await plot.scrollIntoViewIfNeeded();
  const box = await plot.boundingBox();
  await page.mouse.move(box.x + 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width - 2, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();
  await expect(plot).toHaveAttribute('aria-valuetext', /^0 to 25[45]$/);
  await expect(page.locator('.qiv-histogram-summary')).toContainText('Highlighted');

  // over both videos, at the screen's resolution: with all the values, stripes everywhere
  const highlights = page.locator('.video-stage canvas.video-highlight');
  await expect(highlights).toHaveCount(2);
  const shares = () => highlights.evaluateAll(canvases => canvases.map(canvas => {
    const copy = document.createElement('canvas');
    copy.width = canvas.width;
    copy.height = canvas.height;
    const context = copy.getContext('2d');
    context.drawImage(canvas, 0, 0);
    const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let light = 0;
    let shown = 0;
    for (let k = 0; k < data.length; k += 4) {
      if (data[k + 3] === 0) continue;
      shown++;
      if (data[k] > 200 && data[k + 1] > 150 && data[k + 2] < 100) light++;
    }
    return [canvas.width === Math.round(canvas.clientWidth * devicePixelRatio), Math.round(10 * light / shown) / 10];
  }));
  await expect.poll(shares).toEqual([[true, 0.5], [true, 0.5]]);

  // Escape stops highlighting
  await plot.focus();
  await page.keyboard.press('Escape');
  await expect(highlights).toHaveCount(0);
});

// It used to keep its page layout in full screen: the videos at the top left, an empty band under them
test('takes the whole screen, the videos centered and as large as they fit', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await setup(page, { manifests: {
    new: { 'video.mp4': { st_size: videos.new.length, md5: 'new' } },
    ref: { 'video.mp4': { st_size: videos.ref.length, md5: 'ref' } },
  } });
  await loaded(page.getByLabel('New video'));
  await loaded(page.getByLabel('Reference video'));
  await page.getByRole('button', { name: 'Full screen' }).click();
  await expect.poll(() => page.evaluate(() => document.fullscreenElement?.classList.contains('video-viewer'))).toBe(true);
  const boxes = async () => {
    const [stage, header, transport] = await Promise.all(['.video-stage', '.qiv-header', '.video-transport'].map(s => page.locator(s).boundingBox()));
    return { stage, top: header.y + header.height, bottom: transport.y };
  };
  // the transport at the bottom of the screen, the videos centered above it. In Firefox, full screen is as large as the
  // screen, not as the viewport
  const centered = async () => {
    const { stage, top, bottom } = await boxes();
    const [width, height] = await page.evaluate(() => [window.innerWidth, window.innerHeight]);
    const room = bottom - top;
    return [
      Math.abs((stage.y - top) - (bottom - stage.y - stage.height)) <= 2,
      Math.abs((stage.x) - (width - stage.x - stage.width)) <= 2,
      // they fill the room's width or its height
      width - 24 - stage.width <= 2 || room - stage.height <= 4,
      bottom > height - 60,
    ];
  };
  for (const mode of ['Side by side', 'Wipe', 'Single', 'Difference']) {
    await page.getByRole('radio', { name: mode }).click();
    await expect.poll(centered, mode).toEqual([true, true, true, true]);
  }
  // the difference between the videos (the default), on a wide screen: under them, larger than in a row of 3
  await expect(page.getByRole('button', { name: 'With the videos' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.video-stage')).toHaveClass(/video-stacked/);
  const { stage } = await boxes();
  expect(stage.width).toBeGreaterThan(1280 * 2 / 3);
  // zoomed in, the videos fill the empty bands above and under them, and the pixel under the pointer stays there
  await page.getByRole('radio', { name: 'Side by side' }).click();
  const readout = page.locator('.qiv-readout');
  const fitted = (await boxes()).stage;
  expect(fitted.height).toBeLessThan(450);
  await page.mouse.move(fitted.x + fitted.width * 0.2, fitted.y + fitted.height * 0.3);
  await expect(readout).toContainText(/x \d+ y \d+/);
  const position = async () => (await readout.textContent()).match(/x (\d+) y (\d+)/).slice(1).map(Number);
  const [x, y] = await position();
  for (let i = 0; i < 4; i++) await page.mouse.wheel(0, -200);
  await expect.poll(async () => {
    const { stage, top, bottom } = await boxes();
    return bottom - top - stage.height <= 4;
  }).toBe(true);
  const [zoomed_x, zoomed_y] = await position();
  expect(Math.abs(zoomed_x - x)).toBeLessThanOrEqual(1);
  expect(Math.abs(zoomed_y - y)).toBeLessThanOrEqual(1);
  await page.keyboard.press('0');
  await expect.poll(async () => (await boxes()).stage.height).toBe(fitted.height);
  await page.getByRole('radio', { name: 'Difference' }).click();
  await expect(page.locator('.video-stage')).toHaveClass(/video-stacked/);
  // f leaves
  await page.locator('.video-stage').hover();
  await page.keyboard.press('f');
  await expect.poll(() => page.evaluate(() => !!document.fullscreenElement)).toBe(false);
  await expect(page.locator('.video-stage')).not.toHaveClass(/video-stacked/);
  // a screen a bit less wide than the videos: side by side still means it. Browsers don't resize a window in full screen
  await page.getByRole('radio', { name: 'Side by side' }).click();
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.getByRole('button', { name: 'Full screen' }).click();
  await expect.poll(async () => (await boxes()).bottom).toBeGreaterThan(await page.evaluate(() => window.innerHeight) - 60);
  await expect(page.locator('.video-stage')).not.toHaveClass(/video-stacked/);
});
