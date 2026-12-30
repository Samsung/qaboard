// The Inputs page, the Collections page and a collection's page, against a mocked API: they load, select, open the viewer, without errors.
import fs from 'node:fs';
import zlib from 'node:zlib';
import { test, expect } from './fixtures/test';
import { info, tile } from './fixtures/iiif';

const project = 'group/repo';
const commit = {
  id: 'abc123', hexsha: 'abc123', project_id: project, branch: 'master', committer_name: 'Alice', message: 'Hello world',
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z', latest_output_datetime: '2026-09-01T10:00:00Z',
  batches: {}, data: {}, parents: [],
};
const inputs = Array.from({ length: 30 }, (_, i) => ({
  id: i + 1, database: '/data', path: `night/IMG_${i + 1}.raw`, name: `IMG_${i + 1}.raw`, folder: 'night', runs: 2,
  first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z', thumbnail_url: `/api/v1/inputs/${i + 1}/thumbnail?project=${encodeURIComponent(project)}`,
}));
const collection = {
  id: 7, project, name: 'night/hard-cases', ref: 'night/hard-cases', description: '', created_by: { id: 1, user_name: 'alice' },
  created_at: '2026-09-01T10:00:00Z', updated_at: '2026-09-01T10:00:00Z', archived: false, latest_version: 1, size: 3,
  favorite: false, pinned_for: [], pinned: false, can_edit: true, inherited: false,
};
const version = { version: 1, created_by: { id: 1, user_name: 'alice' }, created_at: '2026-09-01T10:00:00Z', notes: '', size: 3 };

// Longest matching prefix wins
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { id: project, data: { qatools_config: {} }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
  '/api/v1/project': { qatools_config: {} },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commits': [commit],
  '/api/v1/commit-counts': { all: 1, mine: 1, without_ci: 0 },
  '/api/v1/batches': [],
  '/api/v1/inputs': {
    inputs, total: inputs.length, databases: [{ database: '/data', count: 30 }], root: '/data', location: '/data', here: 0,
    folders: [{ folder: '/data/night', name: 'night', count: 30 }],
    metadata: [{ key: 'weather', count: 30, distinct: 2, values: [{ value: 'rain', count: 20 }, { value: 'snow', count: 10 }] }],
    dates: {
      recorded: { count: 30, unknown: 0, days: [['2025-03-12', 20], ['2026-08-30', 10]], estimated: { file: 8, run: 2 } },
      modified: { count: 30, unknown: 0, days: [['2026-08-31', 30]] },
    },
  },
  '/api/v1/inputs/2': { ...inputs[1], runs: [] },
  '/api/v1/collections': { collections: [collection] },
  '/api/v1/collections/7': { ...collection, version, versions: [version] },
  '/api/v1/collections/7/inputs': { inputs: inputs.slice(0, 3), total: 3 },
};

const mockApi = async page => {
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    // no thumbnails: the grid shows placeholders
    if (/\/(thumbnail|file)$/.test(pathname)) return route.fulfill({ status: 404, json: { error: 'No decoder', reason: 'no_thumbnail' } });
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname === k || pathname.startsWith(`${k}/`) || pathname.startsWith(`${k}?`));
    return route.fulfill({ json: key ? api[key] : {} });
  });
};

test.beforeEach(async ({ page }, testInfo) => {
  testInfo.errors_seen = [];
  page.on('console', msg => msg.type() === 'error' && !/Failed to load resource/.test(msg.text()) && testInfo.errors_seen.push(msg.text()));
  page.on('pageerror', error => testInfo.errors_seen.push(error.message));
  await mockApi(page);
});

// oxlint-disable-next-line no-empty-pattern
test.afterEach(async ({}, testInfo) => {
  expect(testInfo.errors_seen, 'errors in the browser console').toEqual([]);
});

test('inputs: select, then open one', async ({ page }) => {
  await page.goto(`/${project}/inputs`);
  await expect(page.getByRole('heading', { name: 'Inputs' })).toBeVisible();
  await page.getByRole('gridcell', { name: 'IMG_1.raw' }).click();
  await page.getByRole('gridcell', { name: 'IMG_3.raw' }).click({ modifiers: ['Shift'] });
  await expect(page.getByText('3 inputs selected')).toBeVisible();
  // the placeholders say why there's no preview
  await expect(page.getByText('No preview for .raw').first()).toBeVisible();
  await page.getByRole('gridcell', { name: 'IMG_2.raw' }).dblclick();
  await expect(page.getByRole('dialog', { name: /IMG_2.raw/ })).toBeVisible();
  await expect(page).toHaveURL(/input=night\/IMG_2.raw/);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('inputs: filter by date, in the timeline and the calendar', async ({ page }) => {
  await page.goto(`/${project}/inputs`);
  await page.getByRole('button', { name: 'March 2025: 20 inputs' }).click();
  await expect(page).toHaveURL(/recorded=2025-03-01\.\.2025-03-31/);
  await expect(page.getByText('recorded March 2025', { exact: true })).toBeVisible();
  // the slider under it: dragged from March's start to its end, it starts in April
  await page.getByRole('button', { name: 'Clear the days recorded' }).click();
  const start = page.getByRole('slider', { name: 'Start of the days recorded' });
  await expect(start).toHaveAttribute('aria-valuetext', 'no limit');
  const [handle, bar] = [await start.boundingBox(), await page.getByRole('button', { name: 'March 2025: 20 inputs' }).boundingBox()];
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
  await page.mouse.down();
  await page.mouse.move(handle.x + handle.width / 2 + bar.width, handle.y, { steps: 5 });
  await expect(page.getByText('since Apr 1, 2025', { exact: true })).toBeVisible();
  await page.mouse.up();
  await expect(page).toHaveURL(/recorded=2025-04-01\.\.(&|$)/);
  // only a first day, once the calendar closes, is "since"
  await page.getByRole('button', { name: 'Clear the days recorded' }).click();
  await page.getByLabel('First day recorded').click();
  await expect(page.getByText('About a year ago')).toBeVisible();
  await page.getByLabel('First day recorded').fill('2025-03-05');
  await page.getByRole('heading', { name: 'Inputs' }).click();
  await expect(page).toHaveURL(/recorded=2025-03-05\.\.(&|$)/);
  await expect(page.getByText('recorded since Mar 5, 2025')).toBeVisible();
});

test('a collection', async ({ page }) => {
  await page.goto(`/${project}/collections/7`);
  await expect(page.getByRole('heading', { name: /hard-cases/ })).toBeVisible();
  await expect(page.getByRole('gridcell', { name: 'IMG_3.raw' })).toBeVisible();
  await page.getByRole('tab', { name: /Batch file/ }).click();
  await expect(page.getByLabel('qa/batches.yaml')).toContainText(/collections:\s+- night\/hard-cases@1/);
  await expect(page.getByLabel('qa/batches.yaml')).not.toContainText('- collection:');
  await page.getByRole('tab', { name: /Python/ }).click();
  await expect(page.getByRole('tabpanel', { name: 'Python' })).toContainText('for item in collection:');
  // back to the Collections: their own page, apart from the Inputs
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: /Collections/ }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/collections$`));
});

test('the Collections page, from the sidebar', async ({ page }) => {
  await page.goto(`/${project}/inputs`);
  const entry = page.getByRole('navigation', { name: 'Navigation' }).getByRole('link', { name: /^Collections/ });
  await expect(entry).toHaveAttribute('href', `/${project}/collections`);
  await entry.click();
  await expect(page.getByRole('heading', { name: 'Collections', exact: true })).toBeVisible();
  await expect(entry).toHaveClass(/bp6-active/);
  await expect(page.getByRole('navigation', { name: 'Navigation' }).getByRole('link', { name: /^Inputs/ })).not.toHaveClass(/bp6-active/);
  await page.getByRole('searchbox', { name: 'Search collections' }).fill('hard');
  await expect(page.getByRole('link', { name: 'hard-cases' })).toBeVisible();
  await page.getByRole('button', { name: 'New collection' }).click();
  await page.getByRole('region', { name: 'New collection' }).getByRole('link', { name: /Select inputs/ }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/inputs`));
});

// A PNG of w x h pixels (a gradient), for an input browsers decode: the image viewer opens its file
const crc_table = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = buffer => {
  let c = 0xffffffff;
  for (const byte of buffer) c = crc_table[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
const png = (w, h) => {
  const chunk = (type, data) => {
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length);
    const body = Buffer.concat([Buffer.from(type), data]);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(body));
    return Buffer.concat([length, body, crc]);
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(w, 0);
  header.writeUInt32BE(h, 4);
  header.set([8, 2, 0, 0, 0], 8);
  const rows = Buffer.concat(Array.from({ length: h }, (_, y) => Buffer.from([0, ...Array.from({ length: w }, (_, x) => [x % 256, y % 256, 128]).flat()])));
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', header), chunk('IDAT', zlib.deflateSync(rows)), chunk('IEND', Buffer.alloc(0))]);
};

test('inputs: draw an annotation in the viewer', async ({ page }) => {
  const chart = { id: 31, database: '/data', path: 'day/chart.png', name: 'chart.png', folder: 'day', runs: 1, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' };
  const sandbox = { id: 5, project, name: 'sandbox', description: '', kind: 'personal', shared: false, mine: true, can_edit: true, can_share: true, archived: false, inherited: false, count: 0 };
  const created = [];
  // after beforeEach's: these routes win
  await page.route('**/api/v1/annotation-sets**', route => route.fulfill({ json: { sets: [sandbox], can_create: true } }));
  await page.route('**/api/v1/inputs/31**', async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith('/file')) return route.fulfill({ body: png(400, 200), contentType: 'image/png' });
    if (pathname.endsWith('/annotations') && request.method() === 'POST') {
      const body = request.postDataJSON();
      created.push(body);
      return route.fulfill({ status: 201, json: { id: 100, set_id: body.set, input_id: 31, ...body, version: 1, can_edit: true, created_by: { id: 1, user_name: 'alice' }, created_at: '2026-11-26T10:00:00Z' } });
    }
    if (pathname.endsWith('/annotations')) return route.fulfill({ json: { annotations: [], sets: [sandbox] } });
    return route.fulfill({ json: { ...chart, runs: [] } });
  });
  await page.goto(`/${project}/inputs?input=31`);
  const viewer = page.getByRole('dialog', { name: /chart.png/ });
  await expect(viewer).toBeVisible();
  const panel = viewer.getByRole('region', { name: 'Annotations' });
  await expect(panel.getByRole('combobox', { name: 'Draw into' })).toHaveValue('5');
  // the image, then the Draw tool (r): drag on it
  const editor = viewer.getByTestId('qiv-region-editor');
  await expect(viewer.getByRole('button', { name: 'Draw', exact: true })).toBeVisible();
  // the image is shown (its zoom is known)
  await expect(viewer.locator('.qiv-zoom')).toHaveText(/%/);
  await page.mouse.move(1, 1);
  await page.keyboard.press('r');
  await expect(viewer.getByRole('button', { name: 'Draw', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const box = await editor.boundingBox();
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 5 });
  await page.mouse.up();
  await expect.poll(() => created.length).toBe(1);
  // a box: its region in the input's pixels, in the set drawn into, without labels yet
  expect(created[0]).toMatchObject({ set: 5, method: 'manual', labels: [], region: { image_width: 400, image_height: 200 } });
  expect(created[0].region.w).toBeGreaterThan(10);
  expect(created[0].region.h).toBeGreaterThan(10);
  // selected, to label it and adjust its rectangle; drawing goes on
  const details = panel.getByRole('region', { name: 'Selected annotation' });
  await expect(details.getByRole('textbox', { name: 'w (pixels)' })).toHaveValue(String(created[0].region.w));
  await expect(viewer.getByRole('button', { name: 'Draw', exact: true })).toHaveAttribute('aria-pressed', 'true');
  // Esc leaves the label's field, unselects, stops drawing, then closes the viewer
  await expect(editor.getByRole('combobox', { name: 'Label' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(details).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(details).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(viewer.getByRole('button', { name: 'Draw', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(viewer).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(viewer).toHaveCount(0);
});

test("inputs: a big image's thumbnail shows at its place, then its tiles, or its file, downloaded once", async ({ page }) => {
  const chart = { id: 31, database: '/data', path: 'day/chart.png', name: 'chart.png', folder: 'day', runs: 1, image_width: 400, image_height: 200, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' };
  const asked = [];
  let answer;
  const answered = new Promise(resolve => { answer = resolve; });
  await page.route('**/api/v1/inputs/31**', async route => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/thumbnail')) return route.fulfill({ body: png(100, 50), contentType: 'image/png' });
    if (pathname.endsWith('/annotations')) return route.fulfill({ json: { annotations: [], sets: [] } });
    if (pathname.endsWith('/file')) asked.push('api');
    return route.fulfill({ json: { ...chart, runs: [], file_url: '/s/data/day/chart.png', size: 5e6, tiles: true } });
  });
  // no image server
  await page.route('**/iiif/**', route => { asked.push('tiles'); return route.fulfill({ status: 502 }); });
  await page.route('**/s/data/day/chart.png', async route => {
    asked.push('file');
    await answered;
    return route.fulfill({ body: png(400, 200), contentType: 'image/png' });
  });
  await page.goto(`/${project}/inputs?input=31`);
  const viewer = page.getByRole('dialog', { name: /chart.png/ });
  const placeholder = viewer.locator('.qiv-placeholder');
  await expect(placeholder).toBeVisible();
  await expect.poll(() => asked).toContain('file');
  const before = await placeholder.boundingBox();
  answer();
  await expect(placeholder).toHaveCount(0);
  const after = await viewer.locator('.qiv-osd').first().boundingBox();
  for (const side of ['x', 'y', 'width', 'height']) expect(Math.abs(after[side] - before[side]), side).toBeLessThan(2);
  expect(asked.filter(what => what !== 'tiles')).toEqual(['file']);
});

// Two people in unrelated projects, on the same image. The server's rules (backend/inputs/annotations.py), on `state`
const annotations_server = async (page, me, where, state) => {
  const chart = { id: 31, database: '/data', path: 'day/chart.png', name: 'chart.png', folder: 'day', runs: 1, image_width: 400, image_height: 200, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' };
  const seen = set => set.kind === 'everyone' || (set.kind === 'project' ? set.project === where : set.created_by.id === me.id);
  const as_me = set => {
    const mine = set.created_by.id === me.id;
    return { ...set, shared: set.kind !== 'personal', mine, can_share: mine, can_edit: mine || set.others_can_edit, archived: false, inherited: false, count: state.annotations.filter(f => f.set_id === set.id).length };
  };
  const sets = () => state.sets.filter(seen).map(as_me);
  const annotators = set => state.people.map(user => ({ user, count: state.annotations.filter(f => f.set_id === set.id && f.created_by.id === user.id).length })).filter(a => a.count);
  await page.route('**/api/v1/user/me/', route => route.fulfill({ json: { is_authenticated: true, is_active: true, is_anonymous: false, user_id: me.id, user_name: me.user_name, full_name: me.full_name } }));
  await page.route('**/api/v1/annotation-sets**', route => {
    const request = route.request();
    const id = Number(new URL(request.url()).pathname.split('/')[4]);
    const set = state.sets.find(s => s.id === id);
    if (request.method() === 'PATCH') {
      const { project: from, ...fields } = request.postDataJSON();
      Object.assign(set, fields, fields.kind ? { project: fields.kind === 'project' ? from : null } : {});
    }
    return route.fulfill({ json: set ? { ...as_me(set), annotators: annotators(set), labels: [] } : { sets: sets(), can_create: true, own_set_name: `${me.user_name}/annotations` } });
  });
  await page.route('**/api/v1/inputs/31**', route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith('/file')) return route.fulfill({ body: png(400, 200), contentType: 'image/png' });
    if (pathname.endsWith('/annotations') && request.method() === 'POST') {
      const { set: set_ref, ...body } = request.postDataJSON();
      const name = `${me.user_name}/annotations`;
      if (set_ref === undefined && !state.sets.some(s => s.name === name))
        state.sets.push({ id: state.sets.length + 1, name, description: '', kind: 'everyone', project: null, others_can_edit: false, created_by: me });
      const set_id = set_ref ?? state.sets.find(s => s.name === name).id;
      state.annotations.push({ id: 100 + state.annotations.length, set_id, input_id: 31, ...body, version: 1, created_by: me, created_at: '2026-11-26T10:00:00Z' });
      return route.fulfill({ status: 201, json: { ...state.annotations.at(-1), can_edit: true } });
    }
    const shown = sets().filter(s => s.count > 0);
    if (pathname.endsWith('/annotations')) return route.fulfill({ json: {
      annotations: state.annotations.filter(f => shown.some(s => s.id === f.set_id)).map(f => ({ ...f, can_edit: shown.find(s => s.id === f.set_id).can_edit })), sets: shown, image_width: 400, image_height: 200,
    } });
    return route.fulfill({ json: { ...chart, runs: [] } });
  });
  const open = async () => {
    await page.goto(`/${where}/inputs?input=31`);
    const panel = page.getByRole('dialog', { name: /chart.png/ }).getByRole('region', { name: 'Annotations' });
    await expect(panel.getByRole('combobox', { name: 'Draw into' })).toBeVisible();
    return panel;
  };
  return open;
};

test('annotations: two people in unrelated projects see each other\'s, then edit the same set, then one restricts it', async ({ page, context }) => {
  const alice = { id: 1, user_name: 'alice', full_name: 'Alice A' }, bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
  const state = { people: [alice, bob], sets: [], annotations: [] };
  const other = await context.newPage();
  await mockApi(other);
  const open_alice = await annotations_server(page, alice, project, state), open_bob = await annotations_server(other, bob, 'other/project', state);
  const share = async (panel, words, choice) => {
    await panel.getByRole('button', { name: words }).click();
    await panel.page().getByRole('menuitem', { name: choice }).click();
  };

  // no set to make: the first box goes to alice's own, and the panel says it
  let panel = await open_alice();
  await expect(panel.getByRole('combobox', { name: 'Draw into' })).toHaveValue('own');
  await panel.getByRole('button', { name: 'Add region' }).click();
  await expect(panel.getByRole('list', { name: 'Your sets' })).toContainText('alice/annotations');
  await expect(page.getByText('Added a region to your own set, alice/annotations')).toBeVisible();

  // bob sees it from his project, whose it is, and why he can't change it
  let theirs = await open_bob();
  await expect(theirs.getByRole('list', { name: "Others' sets" })).toContainText('by Alice A');
  await theirs.getByRole('button', { name: /^No label/ }).click();
  await expect(theirs.getByRole('region', { name: 'Selected annotation' })).toContainText('Only Alice A edits alice/annotations.');
  await expect(theirs.getByRole('textbox', { name: 'x (pixels)' })).toBeDisabled();

  // alice lets others edit it: bob draws there
  await share(panel, /Only you edit it/, 'Who can edit its annotations: Everyone who sees it');
  await expect.poll(() => state.sets[0].others_can_edit).toBe(true);
  theirs = await open_bob();
  await theirs.getByRole('combobox', { name: 'Draw into' }).selectOption({ label: 'alice/annotations (by Alice A)' });
  await theirs.getByRole('button', { name: 'Add region' }).click();
  await expect.poll(() => state.annotations.map(f => [f.set_id, f.created_by.user_name])).toEqual([[1, 'alice'], [1, 'bob']]);

  // she restricts it to her project: told that bob loses his box first
  panel = await open_alice();
  await share(panel, /sees it, and can edit its annotations/, `Who sees it: People on this project (${project})`);
  const alert = page.getByRole('alertdialog');
  await expect(alert).toContainText('Bob B made 1 annotation in alice/annotations.');
  expect(state.sets[0].kind).toBe('everyone');
  await alert.getByRole('button', { name: `Only show it in ${project}` }).click();
  await expect(panel.getByRole('button', { name: `Only seen from ${project}. Everyone who sees it can edit its annotations.` })).toBeVisible();
  theirs = await open_bob();
  await expect(theirs.getByText('No annotations yet.')).toBeVisible();
});

// A server that keeps the regions of its inputs: { [id]: { path, body, contentType, size? } }. => what it has, by input
const regions_server = async (page, files) => {
  const set = { id: 5, project, name: 'review', description: '', kind: 'everyone', shared: true, mine: true, can_edit: true, can_share: true, archived: false, inherited: false, count: 0 };
  const annotations = Object.fromEntries(Object.keys(files).map(id => [id, []]));
  const list = Object.entries(files).map(([id, { path }]) => ({ id: Number(id), database: '/data', path, name: path.split('/').at(-1), folder: 'day', runs: 1, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' }));
  let next = 100;
  await page.route('**/api/v1/annotation-sets**', route => route.fulfill({ json: new URL(route.request().url()).pathname.endsWith('/labels') ? { labels: [{ label: 'car', count: 3 }, { label: 'person', count: 1 }] } : { sets: [set], can_create: true } }));
  await page.route('**/s/data/**', route => {
    const file = Object.values(files).find(({ path }) => route.request().url().includes(path));
    return route.fulfill({ body: file.body, contentType: file.contentType });
  });
  await page.route(/\/api\/v1\/annotations\/\d+/, route => {
    const id = Number(new URL(route.request().url()).pathname.split('/')[4]);
    const annotation = Object.values(annotations).flat().find(f => f.id === id);
    const { region, project: _project, version: _version, ...rest } = route.request().postDataJSON();
    Object.assign(annotation, rest, { region: { ...annotation.region, ...region }, version: annotation.version + 1 });
    return route.fulfill({ json: annotation });
  });
  await page.route(/\/api\/v1\/inputs(\?|$)/, route => route.fulfill({ json: { ...api['/api/v1/inputs'], inputs: list, total: list.length } }));
  await page.route(/\/api\/v1\/inputs\/\d+/, route => {
    const request = route.request();
    const [, , , , id, what] = new URL(request.url()).pathname.split('/');
    const file = files[id];
    if (what === 'file' || what === 'thumbnail') return route.fulfill({ body: file.body, contentType: file.contentType });
    if (what === 'annotations' && request.method() === 'POST') {
      const { set: set_id, project: _project, ...body } = request.postDataJSON();
      const annotation = { id: next++, set_id, input_id: Number(id), ...body, version: 1, can_edit: true, created_by: { id: 1, user_name: 'alice' }, created_at: '2026-11-26T10:00:00Z' };
      annotations[id].push(annotation);
      return route.fulfill({ status: 201, json: annotation });
    }
    if (what === 'annotations') return route.fulfill({ json: { annotations: annotations[id], sets: [set], image_width: null, image_height: null } });
    return route.fulfill({ json: { ...list.find(input => String(input.id) === id), runs: [], file_url: `/s/data/${file.path}` } });
  });
  return annotations;
};
const drag = async (page, element, from, to) => {
  const box = await element.boundingBox();
  await page.mouse.move(box.x + box.width * from[0], box.y + box.height * from[1]);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * to[0], box.y + box.height * to[1], { steps: 6 });
  await page.mouse.up();
};

test('annotations: mark many regions with the keyboard and the mouse, over two images', async ({ page }) => {
  const image = { body: png(400, 200), contentType: 'image/png' };
  const annotations = await regions_server(page, { 31: { path: 'day/a.png', ...image }, 32: { path: 'day/b.png', ...image } });
  await page.goto(`/${project}/inputs?input=31`);
  const viewer = page.getByRole('dialog', { name: /a.png/ });
  await expect(viewer.locator('.qiv-zoom')).toHaveText(/%/);
  await expect(viewer.getByRole('button', { name: /1\s*car/ })).toBeVisible();
  const editor = page.getByTestId('qiv-region-editor');
  await page.keyboard.press('r');
  // type its label at once: the field has the focus, from the first region
  await drag(page, editor, [0.1, 0.1], [0.3, 0.4]);
  await page.keyboard.type('bus');
  await page.keyboard.press('Enter');
  // then the last one, with Enter alone; and one by its key
  await drag(page, editor, [0.4, 0.1], [0.6, 0.4]);
  await page.keyboard.press('Enter');
  await drag(page, editor, [0.7, 0.1], [0.9, 0.4]);
  await page.keyboard.press('2');
  await expect.poll(() => annotations[31].map(f => f.labels.join())).toEqual(['bus', 'bus', 'person']);
  // the next image: still drawing, and labels chosen before
  await page.keyboard.press('j');
  await expect(page.getByRole('dialog', { name: /b.png/ })).toBeVisible();
  await expect(page.locator('.qiv-zoom')).toHaveText(/%/);
  await page.keyboard.press('1');
  await drag(page, editor, [0.1, 0.5], [0.3, 0.8]);
  await drag(page, editor, [0.4, 0.5], [0.6, 0.8]);
  await expect.poll(() => annotations[32].map(f => f.labels.join())).toEqual(['car', 'car']);
  // those of the image before
  await page.keyboard.press('Control+Shift+V');
  await expect.poll(() => annotations[32].map(f => f.labels.join())).toEqual(['car', 'car', 'bus', 'bus', 'person']);
  expect(annotations[32][2].region).toEqual(annotations[31][0].region);
});

// 4 s of silence, 8 kHz mono
const wav = () => {
  const samples = 4 * 8000, buffer = Buffer.alloc(44 + samples * 2);
  buffer.write('RIFF', 0); buffer.writeUInt32LE(36 + samples * 2, 4); buffer.write('WAVEfmt ', 8);
  buffer.writeUInt32LE(16, 16); buffer.writeUInt16LE(1, 20); buffer.writeUInt16LE(1, 22); buffer.writeUInt32LE(8000, 24);
  buffer.writeUInt32LE(16000, 28); buffer.writeUInt16LE(2, 32); buffer.writeUInt16LE(16, 34); buffer.write('data', 36); buffer.writeUInt32LE(samples * 2, 40);
  return buffer;
};
test('annotations: some seconds of a sound, and a box in a video', async ({ page }) => {
  const annotations = await regions_server(page, {
    41: { path: 'day/wind.wav', body: wav(), contentType: 'audio/wav' },
    42: { path: 'day/garage.mp4', body: fs.readFileSync(new URL('./fixtures/video-new.mp4', import.meta.url)), contentType: 'video/mp4' },
  });
  await page.goto(`/${project}/inputs?input=41`);
  const track = page.getByRole('group', { name: 'Annotations over time' });
  await expect(track).toBeVisible();
  await expect(page.locator('.qa-audio')).toContainText('0:04.000');
  await page.keyboard.press('r');
  await drag(page, track, [0.25, 0.5], [0.5, 0.5]);
  await page.keyboard.type('wind');
  await page.keyboard.press('Enter');
  await expect.poll(() => annotations[41].map(f => [f.labels.join(), f.region.type, Math.round(f.region.start), Math.round(f.region.end), 'x' in f.region])).toEqual([['wind', 'interval', 1, 2, false]]);

  // the page keys go to the next input, whatever plays the arrows
  await page.keyboard.press('PageDown');
  await expect(page.getByRole('dialog', { name: /garage.mp4/ })).toBeVisible();
  const editor = page.getByTestId('qiv-region-editor');
  await expect(editor).toBeVisible();
  await drag(page, editor, [0.2, 0.2], [0.6, 0.6]);
  await page.keyboard.type('logo');
  await page.keyboard.press('Enter');
  await expect.poll(() => annotations[42].map(f => [f.labels.join(), f.region.type, f.region.start])).toEqual([['logo', 'interval', 0]]);
  expect(annotations[42][0].region.end).toBeGreaterThan(0);
  expect(annotations[42][0].region.w).toBeGreaterThan(10);
});

test("inputs: an annotation drawn on a raw's preview is saved in the raw's pixels", async ({ page }) => {
  // the server decoded the raw into a 1000x500 preview; the raw is 4000x2000
  const raw = { id: 32, database: '/data', path: 'night/scene.raw', name: 'scene.raw', folder: 'night', runs: 1, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' };
  const sandbox = { id: 5, project, name: 'sandbox', description: '', kind: 'personal', shared: false, mine: true, can_edit: true, can_share: true, archived: false, inherited: false };
  const created = [];
  await page.route('**/api/v1/annotation-sets**', route => route.fulfill({ json: { sets: [sandbox], can_create: true } }));
  await page.route('**/api/v1/inputs/32**', async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith('/thumbnail')) return route.fulfill({ body: png(1000, 500), contentType: 'image/jpeg' });
    if (pathname.endsWith('/annotations') && request.method() === 'POST') {
      const body = request.postDataJSON();
      created.push(body);
      return route.fulfill({ status: 201, json: { id: 101, set_id: 5, input_id: 32, ...body, version: 1, can_edit: true, created_by: { id: 1, user_name: 'alice' }, created_at: '2026-11-26T10:00:00Z' } });
    }
    if (pathname.endsWith('/annotations')) return route.fulfill({ json: { annotations: [], sets: [sandbox], image_width: 4000, image_height: 2000 } });
    return route.fulfill({ json: { ...raw, runs: [], image_width: 4000, image_height: 2000 } });
  });
  await page.goto(`/${project}/inputs?input=32`);
  const viewer = page.getByRole('dialog', { name: /scene.raw/ });
  const panel = viewer.getByRole('region', { name: 'Annotations' });
  await expect(panel.getByTestId('annotations-frame')).toHaveText("In the input's pixels, 4000×2000: shown on its 1000×500 preview, scaled.");
  await expect(viewer.locator('.qiv-zoom')).toHaveText(/%/);
  await page.mouse.move(1, 1);
  await page.keyboard.press('r');
  const box = await viewer.getByTestId('qiv-region-editor').boundingBox();
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 5 });
  await page.mouse.up();
  await expect.poll(() => created.length).toBe(1);
  // in the raw's pixels: 4 times the preview's
  expect(created[0]).toMatchObject({ set: 5, region: { image_width: 4000, image_height: 2000 }, project });
  expect(created[0].region.w).toBeGreaterThan(400);
  expect(created[0].region.x + created[0].region.w).toBeLessThanOrEqual(4000);
  await expect(panel.getByRole('region', { name: 'Selected annotation' }).getByRole('textbox', { name: 'w (pixels)' })).toHaveValue(String(created[0].region.w));
});

test("inputs: a raw opens with the site's image server at its full size, not as a preview, and annotations are in its pixels", async ({ page }) => {
  const raw = { id: 33, database: '/data', path: 'night/full.raw', name: 'full.raw', folder: 'night', runs: 1, image_width: 4000, image_height: 2000, first_run_at: '2026-09-01T10:00:00Z', last_run_at: '2026-09-02T10:00:00Z' };
  const sandbox = { id: 5, project, name: 'sandbox', description: '', kind: 'personal', shared: false, mine: true, can_edit: true, can_share: true, archived: false, inherited: false };
  const picture = { width: 4000, height: 2000, pixel: (x, y) => [x >> 4, y >> 3, 90] };
  const created = [], tiles = [];
  await page.route('**/api/v1/config', route => route.fulfill({ json: { image_servers: { default: '/iiif/2/', 'raw,hex': '/iiif/raws/' } } }));
  await page.route('**/iiif/**', route => {
    const { pathname } = new URL(route.request().url());
    if (!pathname.startsWith('/iiif/raws/data%2Fnight%2Ffull.raw/')) return route.fulfill({ status: 501 });
    const [identifier, ...request] = pathname.replace('/iiif/raws/', '').split('/');
    if (request[0] === 'info.json') return route.fulfill({ json: info(identifier, picture) });
    tiles.push(request.join('/'));
    return route.fulfill({ body: tile(request.join('/'), picture), contentType: 'image/png' });
  });
  await page.route('**/api/v1/annotation-sets**', route => route.fulfill({ json: { sets: [sandbox], can_create: true } }));
  await page.route('**/api/v1/inputs/33**', async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith('/thumbnail')) return route.fulfill({ body: png(1000, 500), contentType: 'image/jpeg' });
    if (pathname.endsWith('/annotations') && request.method() === 'POST') {
      const body = request.postDataJSON();
      created.push(body);
      return route.fulfill({ status: 201, json: { id: 101, set_id: 5, input_id: 33, ...body, version: 1, can_edit: true, created_by: { id: 1, user_name: 'alice' }, created_at: '2026-11-26T10:00:00Z' } });
    }
    if (pathname.endsWith('/annotations')) return route.fulfill({ json: { annotations: [], sets: [sandbox], image_width: 4000, image_height: 2000 } });
    return route.fulfill({ json: { ...raw, runs: [], file_url: '/s/data/night/full.raw', size: 16e6 } });
  });
  await page.goto(`/${project}/inputs?input=33`);
  const viewer = page.getByRole('dialog', { name: /full.raw/ });
  const panel = viewer.getByRole('region', { name: 'Annotations' });
  await expect(panel.getByTestId('annotations-frame')).toHaveText("In the input's pixels, 4000×2000.");
  await expect(viewer.locator('.qiv-zoom')).toHaveText(/%/);
  await expect.poll(() => tiles.length).toBeGreaterThan(0);
  await expect(viewer.getByText('preview', { exact: true })).toHaveCount(0);
  await page.mouse.move(1, 1);
  await page.keyboard.press('r');
  const box = await viewer.getByTestId('qiv-region-editor').boundingBox();
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 5 });
  await page.mouse.up();
  await expect.poll(() => created.length).toBe(1);
  expect(created[0]).toMatchObject({ region: { image_width: 4000, image_height: 2000 } });
  expect(created[0].region.w).toBeGreaterThan(400);
  if (process.env.E2E_SCREENSHOTS) await page.screenshot({ path: `${process.env.E2E_SCREENSHOTS}/raw-image-server.png` });
});

test("a collection's crops: two regions of one input are two tiles, each its region", async ({ page }) => {
  const input = { ...inputs[0], image_width: 4000, image_height: 2000 };
  const crops = [
    { ...input, position: 0, region: { x: 100, y: 200, w: 400, h: 300, image_width: 4000, image_height: 2000 } },
    { ...input, position: 1, region: { x: 2000, y: 1000, w: 800, h: 800, image_width: 4000, image_height: 2000, annotation: { id: 'abcdefghijklmnop', labels: ['flat-dark', 'sky'], set: 'noise/flat', version: 1 } } },
    { ...inputs[1], position: 2 },
  ];
  await page.route('**/api/v1/collections/7/inputs**', route => route.fulfill({ json: { inputs: crops, total: 3 } }));
  await page.route('**/api/v1/inputs/1/thumbnail**', route => route.fulfill({ body: png(1000, 500), contentType: 'image/jpeg' }));
  await page.goto(`/${project}/collections/7`);
  await expect(page.getByRole('gridcell')).toHaveCount(3);
  const regions = page.getByRole('img', { name: /^A region of the input/ });
  await expect(regions).toHaveCount(2);
  await expect(regions.first()).toHaveAttribute('viewBox', '100 200 400 300');
  // the labels its annotation had, else its size
  await expect(page.getByText('400×300', { exact: true })).toBeVisible();
  await expect(page.getByRole('gridcell', { name: / · flat-dark, sky$/ }).getByText('flat-dark, sky', { exact: true })).toBeVisible();
  if (process.env.E2E_SCREENSHOTS) await page.getByRole('grid').screenshot({ path: `${process.env.E2E_SCREENSHOTS}/crops.png` });
});
