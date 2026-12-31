// A commit and its reference with one run each, for the specs of the viewers that read small files: they give the
// visualization of qaboard.yaml, and the files of the new and the reference runs.
import { test as base, expect } from './test';

// Every test checks that the browser's console has no error
export const test = base.extend({
  errors: [async ({ page }, use) => {
    const errors = [];
    page.on('console', msg => msg.type() === 'error' && errors.push(`${msg.text()} ${msg.location().url ?? ''}`));
    page.on('pageerror', error => errors.push(error.message));
    await use(errors);
    expect(errors, 'errors in the browser console').toEqual([]);
  }, { auto: true }],
});

const project = 'group/repo';
const date = '2026-09-01T10:00:00Z';
export const test_input_path = 'lab/sequence-1';

// Plotly, Monaco and three.js are big, and WebGL runs on the CPU in CI: slow to show the first time on a busy machine
export const loading = { timeout: 15_000 };

// - files: { new: { [path in the run's folder]: string or Buffer }, ref: {...} }, input_files: those in the input's folder
// - metrics: { new, ref }
// - view: the page's view, by default the visualizations
export const openCommit = async (page, { qatools_config = {}, files, input_files = {}, metrics = {}, view = 'visualizations' }) => {
  const commit = (hexsha, id, message) => ({
    // without a branch: the reference is called by its id, "ref"
    id: hexsha, hexsha, project_id: project, branch: '', committer_name: 'Alice', message,
    authored_datetime: date, committed_datetime: date, latest_output_datetime: date, parents: [], deleted: false,
    data: { qatools_config },
    batches: { default: {
      id, label: 'default', data: {},
      valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
      outputs: { [id]: {
        id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: metrics[hexsha] ?? {}, data: {},
        is_failed: false, is_pending: false, is_running: false, deleted: false, created_date: date,
        output_dir_url: `/s/mnt/qaboard/${hexsha}/output`,
        test_input_database: 'mnt/database', test_input_path, test_input_metadata: {},
      } },
    } },
  });
  const api = {
    '/api/v1/config': {},
    '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
    '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: date, total_commits: 2 } },
    '/api/v1/project': { qatools_config },
    '/api/v1/project/branches': ['master'],
    '/api/v1/commit/new': commit('new', 1, 'New'),
    '/api/v1/commit/ref': commit('ref', 2, 'Reference'),
  };
  const folders = {
    '/s/mnt/qaboard/new/output/': files.new,
    '/s/mnt/qaboard/ref/output/': files.ref,
    [`/s/mnt/database/${test_input_path}/`]: input_files,
  };
  // same content, same hash
  const manifest = files => Object.fromEntries(Object.entries(files).map(([path, body]) => [path, { st_size: body.length, md5: Buffer.from(body).toString('base64') }]));

  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/v1/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
  await page.route('**/s/**', route => {
    const pathname = decodeURIComponent(new URL(route.request().url()).pathname);
    const folder = Object.keys(folders).find(folder => pathname.startsWith(folder));
    const path = pathname.slice(folder?.length);
    if (folder && path === 'manifest.outputs.json') return route.fulfill({ json: manifest(folders[folder]) });
    const body = folders[folder]?.[path];
    if (body === undefined) return route.fulfill({ status: 404, body: 'Not found' });
    const contentType = path.endsWith('.png') ? 'image/png' : 'application/octet-stream';
    // a part of a file, like nginx: viewers of large files ask for those
    const [, from, to] = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? '') ?? [];
    if (from === undefined) return route.fulfill({ body, contentType });
    const part = Buffer.from(body).subarray(Number(from), Number(to) + 1);
    return route.fulfill({ status: 206, body: part, contentType, headers: { 'Content-Range': `bytes ${from}-${Number(from) + part.length - 1}/${body.length}` } });
  });
  await page.goto(`/${project}/commit/new?reference=ref&selected_views=${view}`);
};

// What the browser shows of an element, for WebGL: a screenshot has what is on the screen, where reading the canvas may
// give nothing between two frames. Specs that use it need a viewport where nothing covers the element.
// { image: the PNG in base64, to tell pictures apart,
//   drawn: how many pixels aren't about the color of the background (the bottom right corner),
//   left, right: the empty margins around what is drawn, from 0 to 1,
//   colors: for each of the colors given, [r, g, b], how many pixels have about this color }
export const picture = async (locator, colors = []) => {
  const image = (await locator.screenshot()).toString('base64');
  const read = await locator.page().evaluate(async ({ image, colors }) => {
    const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${image}`)).blob());
    const { width, height } = bitmap;
    const context = new OffscreenCanvas(width, height).getContext('2d');
    context.drawImage(bitmap, 0, 0);
    const { data } = context.getImageData(0, 0, width, height);
    const is_near = (i, [r, g, b]) => Math.abs(data[i] - r) + Math.abs(data[i + 1] - g) + Math.abs(data[i + 2] - b) < 60;
    const background = data.slice(-4);
    let drawn = 0, min = width, max = -1;
    const counts = colors.map(() => 0);
    for (let i = 0; i < data.length; i += 4) {
      colors.forEach((color, k) => { if (is_near(i, color)) counts[k]++; });
      if (is_near(i, background)) continue;
      drawn++;
      const x = (i / 4) % width;
      min = Math.min(min, x);
      max = Math.max(max, x);
    }
    return { drawn, left: min / width, right: (width - 1 - max) / width, colors: counts };
  }, { image, colors });
  return { image, ...read };
};
