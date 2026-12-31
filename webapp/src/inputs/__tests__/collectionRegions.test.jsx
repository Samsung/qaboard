/**
 * Collections of regions (docs/design/annotations.md, "Crops in collections"): regions whose annotation changed since they
 * were saved, adding one that is there in an older state, what a version changed, and what they're called.
 * Run with: cd webapp && npm test -- collectionRegions
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { RouteMatch, history } from '../../routing/router';
import { route_paths } from '../../routing/route_paths';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { compare_members, member_key, members_words, plan_adding, region_text } from '../api';
import { region_name } from '../InputGrid';
import { crop_member } from '../picked';
import { version_change } from '../CollectionChanges';
import { AddToCollectionDialog } from '../CollectionDialogs';
import CollectionPage from '../CollectionPage';
import InputsPage from '../InputsPage';

// the image viewer needs a canvas, that jsdom doesn't have: inputPicture.test.jsx checks what it's given
vi.mock('../InputImage', () => ({ default: () => null }));

const region = (x, label, annotation) => ({ type: 'bbox', x, y: 0, w: 10, h: 10, image_width: 100, image_height: 100, annotation: { ...(annotation ? { id: annotation } : {}), labels: [label], version: 1 } });
const street = { id: 1, public_id: null, database: '/data', path: 'street.png', name: 'street.png', full_path: '/data/street.png', runs: 1 };
const crop = (x, label, annotation) => ({ ...street, region: region(x, label, annotation) });
const member = (x, annotation) => ({ input: 1, region: { ...region(x, 'car', annotation) } });

describe('words and plans', () => {
  test('regions are called regions, and of how many images', () => {
    expect(members_words([member(0), member(1), { input: 2, region: region(0, 'car') }])).toBe('3 regions of 2 inputs');
    expect(members_words([crop(0, 'car')])).toBe('1 region of 1 input');
    expect(members_words([1, 2, member(0)])).toBe('2 inputs and 1 region');
    expect(members_words([1])).toBe('1 input');
    // what the server counts of a version, or didn't
    expect(members_words({ size: 3, regions: 3, region_inputs: 1 })).toBe('3 regions of 1 input');
    expect(members_words({ size: 1200 })).toBe('1,200 inputs');
  });

  test('some time of an input is a member, with a box or not', () => {
    const time = { type: 'interval', start: 12.4, end: 15 }, box = { x: 1, y: 2, w: 3, h: 4 };
    expect([region_text(time), region_text({ ...time, ...box }), region_text({ ...time, x: null, y: null, w: null, h: null }), region_text(box)]).toEqual(['12.4-15s', '12.4-15s,1,2,3,4', '12.4-15s', '1,2,3,4']);
    expect(member_key({ id: 1, region: time })).toBe('1@12.4-15s');
    expect([region_name(time), region_name({ ...time, annotation: { labels: ['horn'] } }), region_name(box)]).toEqual(['0:12.4–0:15', 'horn', '3×4']);
    // ticked in the Annotations panel
    const annotation = { id: 3, public_id: 'aaa', ...time, x: null, y: null, w: null, h: null, image_width: null, image_height: null, labels: ['horn'] };
    expect(crop_member(street, annotation)).toEqual({ member: { input: 1, region: { ...time, annotation: { id: 'aaa' } } }, input: { ...street, region: { ...time, annotation: { id: 'aaa' } }, member_key: '1@12.4-15s' } });
    // a box needs the size it's in
    expect(crop_member(street, { ...annotation, ...box })).toBe(null);
    expect(crop_member(street, { ...annotation, ...box }, { width: 64, height: 48 }).member.region).toEqual({ ...time, ...box, image_width: 64, image_height: 48, annotation: { id: 'aaa' } });
    expect(crop_member(street, { ...annotation, type: 'bbox', ...box }, { width: 64, height: 48 }).member.region).toEqual({ ...box, image_width: 64, image_height: 48, annotation: { id: 'aaa' } });
  });

  test("adding: a region already there in an older state is replaced, not added next to it", () => {
    const members = [member(0, 'aaa'), member(20, 'bbb'), member(40, 'ccc'), 7];
    const changed = { regions: [{ region: region(20, 'truk', 'bbb') }] };
    // aaa moved, bbb has other labels at the same place, ccc is the same, ddd is new, without an annotation, a whole input
    const plan = plan_adding(members, [member(5, 'aaa'), member(20, 'bbb'), member(40, 'ccc'), member(60, 'ddd'), member(80), 7, 8, 8], changed);
    expect(plan).toEqual({ replaces: ['aaa', 'bbb'], already: 2, added: [member(60, 'ddd'), member(80), 8] });
  });

  test('what a version changed', () => {
    const keyed = inputs => inputs.map(input => ({ ...input, member_key: member_key(input) }));
    const compared = compare_members(keyed([crop(0, 'car'), crop(20, 'truk')]), keyed([crop(20, 'car'), crop(40, 'car')]));
    expect(compared.added.map(m => m.input.region.x)).toEqual([40]);
    expect(compared.removed.map(m => m.input.region.x)).toEqual([0]);
    expect(compared.changed.map(m => [m.was.region.annotation.labels, m.input.region.annotation.labels])).toEqual([[['truk'], ['car']]]);
    expect(version_change({ added: 1, removed: 1, changed: 0 })).toBe('+1 −1');
    expect(version_change({ added: 0, removed: 2, changed: 3 })).toBe('−2, 3 changed');
    expect(version_change({ added: 0, removed: 0, changed: 0 })).toBe('');
    // the first one, or one the server didn't count
    expect(version_change({ added: null })).toBe(undefined);
  });
});

const alice = { is_logged: true, user_id: 1, user_name: 'alice' };
const collection = { id: 7, name: 'cars', project: 'p', latest_version: 2, size: 3, shared: false, mine: true, can_edit: true };
const versions = [
  { version: 2, size: 3, regions: 3, region_inputs: 1, added: 1, removed: 0, changed: 0 },
  { version: 1, size: 2, regions: 2, region_inputs: 1, added: null, removed: null, changed: null },
];
const members = [crop(0, 'truk', 'aaa'), crop(20, 'car', 'bbb'), crop(40, 'car', 'ccc')];
const changed = { version: 2, total: 2, counts: { moved: 1, relabeled: 1, deleted: 1 }, regions: [
  { input: street, region: members[0].region, changes: ['moved', 'relabeled'], now: { region: { x: 4, y: 0, w: 10, h: 10 }, labels: ['car'], description: '' } },
  { input: street, region: members[2].region, changes: ['deleted'], now: null },
] };

const stub = answers => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(init.body) : undefined });
    const all = {
      'GET /api/v1/collections/7/changed-regions': changed,
      'GET /api/v1/collections/7/inputs': { inputs: members, total: 3 },
      'GET /api/v1/collections/7/inputs?version=1': { inputs: members.slice(0, 2), total: 2 },
      'GET /api/v1/collections/7': { ...collection, version: versions[0], versions },
      'GET /api/v1/collections': { collections: [collection], can_create: true },
      'POST /api/v1/collections/7/versions': { ...collection, latest_version: 3, version: { version: 3, size: 2 } },
      ...answers,
    };
    const key = Object.keys(all).sort((a, b) => b.length - a.length).find(k => `${method} ${url}`.startsWith(k));
    const answer = key ? all[key] : {};
    const [status, data] = typeof answer === 'function' ? answer() : [200, answer];
    return new Response(JSON.stringify(data), { status });
  }));
  return calls;
};
const render = (ui, url = '/p/collections/7') => {
  history.replace(url);
  renderWithProviders(<HistoryRouter history={history}><RouteMatch match={{ path: route_paths.collection, url: url.split('?')[0], params: { project_id: 'p', collection_id: '7' } }}>{ui}</RouteMatch></HistoryRouter>, { user: alice });
};
const posted = calls => calls.filter(c => c.method === 'POST' && c.url.endsWith('/versions')).map(c => c.body);
afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(toaster.show).mockClear();
});

describe("a collection's page", () => {
  test("a region's tile doesn't count the annotations of the whole input", async () => {
    stub({ 'GET /api/v1/collections/7/inputs': { inputs: [{ ...members[0], annotations: 5 }, { ...street, id: 9, path: 'whole.png', name: 'whole.png', annotations: 5 }], total: 2 } });
    render(<CollectionPage/>);
    const count = '5 annotations in the sets shown';
    expect(within(await screen.findByRole('gridcell', { name: /whole\.png/ })).getByTitle(count)).toBeInTheDocument();
    expect(within(screen.getByRole('gridcell', { name: /street\.png/ })).queryByTitle(count)).toBeNull();
  });

  test('says which regions changed since they were saved, and updates them in one click', async () => {
    const calls = stub();
    render(<CollectionPage/>);
    expect(await screen.findByText('2 regions changed since they were saved: 1 moved, 1 relabeled, 1 deleted')).toBeInTheDocument();
    // on their tiles
    const tiles = await screen.findAllByRole('gridcell', { name: /street\.png/ });
    expect(tiles.map(tile => /(\w[\w, ]*) since/.exec(tile.textContent)?.[1] ?? null)).toEqual([expect.stringContaining('moved, relabeled'), null, expect.stringContaining('deleted')]);
    fireEvent.click(screen.getByRole('button', { name: 'Which ones' }));
    const which = screen.getByRole('list', { name: 'Regions that changed' });
    expect(within(which).getAllByRole('listitem').map(li => li.textContent)).toEqual([
      'street.png · truk: Moved to (4, 0). Labels: +car −truk', 'street.png · car: Deleted']);
    fireEvent.click(screen.getByRole('button', { name: 'Update the 2' }));
    await waitFor(() => expect(posted(calls)).toEqual([{ base_version: 2, update_regions: true }]));
    await waitFor(() => expect(toaster.show).toHaveBeenCalled());
    // asked again: they're as they are now
    await waitFor(() => expect(calls.filter(c => c.url.includes('/changed-regions')).length).toBeGreaterThan(1));
  });

  test('regions in time: tiles say when, over the whole picture, and the code cuts them', async () => {
    const time = { type: 'interval', start: 12.4, end: 15 };
    const video = { ...street, path: 'a.mp4', name: 'a.mp4', full_path: '/data/a.mp4', image_width: 100, image_height: 100 };
    const listed = [{ ...video, region: time }, { ...video, region: { ...time, x: 1, y: 2, w: 30, h: 40, annotation: { labels: ['car'] } } }];
    stub({ 'GET /api/v1/collections/7/inputs': { inputs: listed, total: 2 }, 'GET /api/v1/collections/7/changed-regions': { version: 2, total: 0, counts: {}, regions: [] } });
    render(<CollectionPage/>);
    const [whole, boxed] = await screen.findAllByRole('gridcell', { name: /a\.mp4/ });
    expect(whole).toHaveTextContent('0:12.4–0:15');
    expect(whole.querySelector('img')).not.toBeNull();
    expect(whole.querySelector('.qa-input-crop, .qa-input-crop-unknown')).toBeNull();
    expect(boxed).toHaveTextContent('car');
    expect(boxed.querySelector('svg.qa-input-crop')).toHaveAttribute('viewBox', '1 2 30 40');
    expect(within(boxed).getByRole('img', { name: 'A region of the input: car: 0:12.4–0:15, x 1, y 2, 30×40 px' })).toBeInTheDocument();
  });

  test("an older version, and who can't edit it: nothing to click", async () => {
    stub({ 'GET /api/v1/collections/7': { ...collection, can_edit: false, version: versions[0], versions } });
    render(<CollectionPage/>);
    expect(await screen.findByText('Who edits the collection can update them.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Update/ })).toBeNull();
  });

  test('regions, not inputs; what a version changed, and which', async () => {
    const calls = stub({ 'GET /api/v1/collections/7/changed-regions': { total: 0, counts: {}, regions: [] } });
    render(<CollectionPage/>);
    expect((await screen.findAllByText('3 regions of 1 input')).length).toBeGreaterThan(1);
    expect(screen.queryByText('3 inputs')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '+1: what @2 changed' }));
    const dialog = await screen.findByRole('dialog', { name: '@2, compared with @1' });
    expect(await within(dialog).findByRole('heading', { name: 'Added: 1 region of 1 input' })).toBeInTheDocument();
    expect(within(dialog).queryByText(/Removed/)).toBeNull();
    expect(calls.filter(c => c.url.includes('/inputs?version=')).length).toBeGreaterThan(1);
  });

  test('removing a region: the notes say it', async () => {
    const calls = stub({ 'GET /api/v1/collections/7/changed-regions': { total: 0, counts: {}, regions: [] } });
    render(<CollectionPage/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.click((await screen.findAllByRole('gridcell', { name: /street\.png/ }))[1]);
    const bar = screen.getByRole('region', { name: 'Editing' });
    expect(bar).toHaveTextContent('1 region of 1 input selected');
    fireEvent.click(within(bar).getByRole('button', { name: 'Remove 1' }));
    fireEvent.click(within(bar).getByRole('button', { name: 'Save version 3' }));
    await waitFor(() => expect(posted(calls)).toHaveLength(1));
    expect(posted(calls)[0]).toMatchObject({ base_version: 2, notes: 'Removed 1 region of 1 input' });
    expect(posted(calls)[0].inputs.map(i => i.region.x)).toEqual([0, 40]);
  });

  test('the code to copy crops the regions; not without any', async () => {
    stub();
    render(<CollectionPage/>, '/p/collections/7?tab=yaml');
    expect(await screen.findByLabelText('qa/main.py')).toHaveTextContent('if context.annotation:');
    fireEvent.click(screen.getByRole('tab', { name: /Python/ }));
    await waitFor(() => expect(screen.getByLabelText('Python', { selector: 'pre' })).toHaveTextContent('image.crop((x, y, x + w, y + h))'));
  });
});

test('Add to collection: a region moved since replaces the older one (bug: the collection had both)', async () => {
  const calls = stub();
  const onClose = vi.fn();
  const ids = [{ input: 1, region: { ...region(4), annotation: { id: 'aaa' } } }, { input: 1, region: region(60, 'car', 'ddd') }];
  render(<AddToCollectionDialog project="p" ids={ids} inputs={[]} isOpen onClose={onClose} initial={7}/>);
  expect(await screen.findByText(/it is in it as it was before its annotation changed/)).toHaveTextContent('1 will be added, 1 replaced: it is in it');
  fireEvent.click(screen.getByRole('button', { name: 'Save version 3' }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  const [body] = posted(calls);
  expect(body).toMatchObject({ update_regions: ['aaa'], notes: 'Added 1 region of 1 input, replaced 1 region by its annotation as it is now' });
  // the server puts the annotation as it is now where the older one was
  expect(body.inputs.map(i => i.region.x)).toEqual([0, 20, 40, 60]);
});

describe('from the Inputs page, filtered by a set or a label', () => {
  const found = [2, 3].map(id => ({ ...street, id, path: `${id}.png`, name: `${id}.png`, annotations: 2 }));
  const regions = [[2, 0], [2, 20], [3, 0], [9, 0]].map(([input, x]) => ({ input, region: { type: 'bbox', x, y: 0, w: 10, h: 10, annotation: { id: `f${input}-${x}` } } }));
  const page = url => {
    const calls = [];
    vi.stubGlobal('fetch', vi.fn(async (address, init = {}) => {
      const { pathname, searchParams } = new URL(address, 'http://localhost');
      const body = init.body ? JSON.parse(init.body) : undefined;
      calls.push({ method: init.method ?? 'GET', url: address, body });
      const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
      if (pathname === '/api/v1/inputs' && searchParams.get('fields') === 'regions') return json({ regions, too_many: false, max: 50000 });
      if (pathname === '/api/v1/inputs') return json({ inputs: found, total: 2, databases: [], folders: [], annotation_sets: [{ id: 3, name: 'truth/objects', count: 2 }], labels: [{ label: 'car', count: 2 }] });
      if (pathname === '/api/v1/collections' && body) return json({ ...collection, name: body.name }, 201);
      if (pathname === '/api/v1/collections') return json({ collections: [], can_create: true, can_share: true });
      return json({});
    }));
    history.replace(url);
    renderWithProviders(<HistoryRouter history={history}><RouteMatch match={{ path: route_paths.inputs, url: '/p/inputs', params: { project_id: 'p' } }}><InputsPage/></RouteMatch></HistoryRouter>, { user: alice });
    return calls;
  };
  const save = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Select all' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save as collection' }));
    const dialog = await screen.findByRole('dialog', { name: /Save as a collection/ });
    fireEvent.change(within(dialog).getByRole('textbox', { name: /Collection name/ }), { target: { value: 'cars' } });
    return dialog;
  };
  const created = calls => calls.find(c => c.method === 'POST' && c.url === '/api/v1/collections')?.body;

  test('asks: their regions, or the images, whole (bug: it saved the images without a word)', async () => {
    const calls = page('/p/inputs?label=car&annotation_set=3');
    const dialog = await save();
    // of the inputs selected only
    const of_regions = await within(dialog).findByRole('radio', { name: 'Their 3 regions labeled car in truth/objects: a run each, about the region' });
    expect(of_regions).toBeChecked();
    expect(calls.find(c => c.url.includes('fields=regions')).url).toMatch(/annotation_set=3&label=car/);
    expect(within(dialog).getByRole('textbox', { name: /Notes/ }).value).toMatch(/^3 regions of 2 inputs, labeled car in truth\/objects\. From Inputs: /);
    // the other choice, and its notes
    fireEvent.click(within(dialog).getByRole('radio', { name: 'The 2 inputs, whole' }));
    expect(within(dialog).getByRole('textbox', { name: /Notes/ }).value).toMatch(/^From Inputs: /);
    fireEvent.click(of_regions);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(created(calls)?.inputs).toEqual(regions.slice(0, 3)));
  });

  test('the images', async () => {
    const calls = page('/p/inputs?label=car');
    const dialog = await save();
    await within(dialog).findByRole('radio', { name: /^Their 3 regions labeled car:/ });
    fireEvent.click(within(dialog).getByRole('radio', { name: 'The 2 inputs, whole' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(created(calls)?.inputs).toEqual([2, 3]));
  });

  test('no question without these filters', async () => {
    const calls = page('/p/inputs?has_annotations=1');
    expect(within(await save()).queryByRole('radio', { name: /regions/ })).toBeNull();
    expect(calls.some(c => c.url.includes('fields=regions'))).toBe(false);
  });
});
