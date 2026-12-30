/**
 * Marking fast (docs/design/annotations-editor.md): the label field next to the region, the labels' keys, copies, undo and redo,
 * and regions in time. What the viewers call: useAnnotationEditor's `viewer` props. The panel's tests: annotations.test.jsx.
 * Run with: cd webapp && npm test -- annotationEditor
 */
import { useEffect } from 'react';
import { screen, fireEvent, waitFor, within, act, cleanup } from '@testing-library/react';

import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { usePrefsStore } from '../../stores/prefs';
import { useAnnotationEditor } from '../useAnnotationEditor';
import { AnnotationsPanel } from '../AnnotationsPanel';
import { RegionLabel } from '../RegionLabel';
import { suggest } from '../labelKeys';
import { pending_annotations } from '../pendingAnnotations';

const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice A' };
const mine = { id: 2, name: 'review', description: '', kind: 'everyone', project: null, shared: true, others_can_edit: false, mine: true, can_edit: true, can_share: true, created_by: { id: 1, full_name: 'Alice A' }, archived: false, inherited: false };
const photo = (id, fields) => ({ id, database: '/data', path: `night/${id}.png`, name: `${id}.png`, image_width: 1000, image_height: 500, runs: 1, ...fields });
const annotation = (id, fields = {}) => ({ id, set_id: 2, input_id: 5, region: { type: 'bbox', x: 10, y: 20, w: 30, h: 40, image_width: 1000, image_height: 500 }, labels: ['day'], method: 'manual', version: 1, can_edit: true, created_by: { id: 1, full_name: 'Alice A' }, ...fields });

// A server that keeps what it's sent: {input id: [annotation]}
const serve = (annotations, { labels = [] } = {}) => {
  const calls = [], gone = new Map();
  let next = 100;
  const all = () => Object.values(annotations).flat();
  const answer = (method, url, body) => {
    const [path] = url.split('?');
    const id = Number(path.split('/')[4]);
    if (path === '/api/v1/annotation-sets') return [200, { sets: [mine], can_create: true, own_set_name: 'alice/annotations' }];
    if (path.endsWith('/labels')) return [200, { labels: labels.map((label, i) => ({ label, count: 9 - i })) }];
    if (path.startsWith('/api/v1/inputs/')) {
      annotations[id] ??= [];
      if (method === 'GET') return [200, { annotations: annotations[id], sets: [mine], image_width: null, image_height: null }];
      const made = annotation(next++, { input_id: id, labels: [], ...body, set_id: 2, region: { type: 'bbox', ...body.region } });
      annotations[id].push(made);
      return [201, made];
    }
    const current = all().find(f => f.id === id) ?? gone.get(id);
    if (path.endsWith('/restore')) {
      annotations[current.input_id].push({ ...current, version: current.version + 1 });
      return [200, annotations[current.input_id].at(-1)];
    }
    const list = annotations[current.input_id];
    if (method === 'DELETE') {
      gone.set(id, { ...current, version: current.version + 1 });
      list.splice(list.indexOf(current), 1);
      return [200, { ...gone.get(id), deleted_at: '2026-12-01T10:00:00Z' }];
    }
    const { version, project: _project, region, ...rest } = body;
    if (version !== current.version) return [409, { reason: 'stale_version', annotation: current }];
    list[list.indexOf(current)] = { ...current, ...rest, region: { ...current.region, ...region }, version: version + 1 };
    return [200, list.find(f => f.id === id)];
  };
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET', body = init.body ? JSON.parse(init.body) : undefined;
    if (method !== 'GET') calls.push({ method, url: url.split('?')[0], body });
    const [status, data] = answer(method, url, body);
    return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  }));
  return { calls, annotations };
};

const editor = { current: null };
// what the test's pages have to save
let pending = null;
const Harness = ({ input, media }) => {
  const state = useAnnotationEditor({ project: 'p', input, media });
  useEffect(() => { editor.current = state; });
  // like the viewers do: next to the region selected
  return <div role="dialog" tabIndex={-1}><AnnotationsPanel editor={state}/>{state.annotation && <RegionLabel editor={state}/>}</div>;
};
const open = async (server, { input = photo(5), media } = {}) => {
  const view = renderWithProviders(<Harness input={input} media={media}/>, { user: alice, siteConfig: {} });
  pending = pending_annotations(view.queryClient, 'p');
  await waitFor(() => expect(editor.current.can_draw && !editor.current.isPending).toBe(true));
  return { ...server, ...view, show: other => view.rerender(<Harness input={other} media={media}/>) };
};
const viewer = () => editor.current.viewer;
const draw = (x, more) => {
  let id;
  act(() => { id = viewer().onRegionCreate({ x, y: 0, w: 20, h: 20, imageWidth: 1000, imageHeight: 500, ...more }); });
  return id;
};
const field = () => screen.queryByRole('combobox', { name: 'Label' });
const type = (text, key = 'Enter') => {
  fireEvent.change(field(), { target: { value: text } });
  if (key) fireEvent.keyDown(field(), { key });
};
const saved = () => waitFor(() => expect(editor.current.saving).toBe(false));
// also once the page is closed
const all_sent = () => waitFor(() => expect(pending?.store.getState().saving ?? 0).toBe(0));
const labels_of = annotations => annotations.map(f => f.labels.join());

afterEach(async () => {
  // Closing saves what's still typed: on this test's server. Later it would fail, and be sent again (keepTrying.js) to the next tests'
  // servers, whose regions have the same ids: their own changes were then refused, as made on an older version
  cleanup();
  await all_sent();
  pending = null;
  vi.unstubAllGlobals();
  vi.mocked(toaster.show).mockClear();
  editor.current = null;
});

describe('the label field, next to the region just drawn', () => {
  test('type, Enter; the next one takes the same with Enter alone', async () => {
    const { annotations } = await open(serve({}));
    draw(1);
    expect(field()).toHaveFocus();
    type('car');
    expect(field()).toBeNull();
    draw(50);
    expect(within(screen.getByRole('listbox', { name: 'Labels' })).getByRole('option', { selected: true })).toHaveTextContent('car');
    fireEvent.keyDown(field(), { key: 'Enter' });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['car', 'car']);
    // quiet: no toast for what works
    expect(toaster.show).not.toHaveBeenCalled();
  });

  test('what is typed is saved when the next one is drawn, or the input changes; Esc drops it', async () => {
    const { annotations, show } = await open(serve({}));
    draw(1);
    type('car', null);
    draw(50);
    await waitFor(() => expect(field()).toHaveValue(''));
    type('bus', null);
    act(() => show(photo(6)));
    await saved();
    await waitFor(() => expect(labels_of(annotations[5])).toEqual(['car', 'bus']));
    draw(1);
    type('nothing', 'Escape');
    await saved();
    expect(labels_of(annotations[6])).toEqual(['']);
  });

  test('it keeps what is typed when the region gets its id', async () => {
    await open(serve({}));
    const temporary = draw(1);
    type('ca', null);
    await waitFor(() => expect(editor.current.selected).not.toBe(temporary));
    expect(field()).toHaveValue('ca');
    expect(field()).toHaveFocus();
    fireEvent.keyDown(field(), { key: 'Escape' });
    await saved();
  });

  test("what's marked is what's saved, however people leave: the text, or what Tab or the arrows took", async () => {
    const { annotations } = await open(serve({}, { labels: ['car-truck'] }));
    await screen.findByRole('button', { name: /1\s*car-truck/ });
    draw(1);
    type('car', null);
    expect(within(screen.getByRole('listbox', { name: 'Labels' })).getByRole('option', { selected: true })).toHaveTextContent('New label car');
    draw(50);
    type('car-', null);
    fireEvent.keyDown(field(), { key: 'Tab' });
    expect(field()).toHaveValue('car-truck');
    fireEvent.keyDown(field(), { key: 'Enter' });
    // nothing typed: nothing is saved by leaving
    draw(100);
    draw(150);
    await saved();
    expect(labels_of(annotations[5])).toEqual(['car', 'car-truck', '', '']);
  });

  test('a suggestion is taken by a click, not before: the viewer is still there when it ends', async () => {
    const { annotations } = await open(serve({}, { labels: ['car'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    draw(1);
    const option = screen.getByRole('option', { name: /car/ });
    fireEvent.mouseDown(option);
    expect(option).toBeInTheDocument();
    fireEvent.click(option);
    expect(field()).toBeNull();
    await saved();
    expect(labels_of(annotations[5])).toEqual(['car']);
  });

  test('drawn by mistake: Ctrl+Z or Delete before anything is typed; the page keys are not for the field', async () => {
    const { annotations } = await open(serve({}));
    const on_page = vi.fn();
    window.addEventListener('keydown', on_page);
    for (const key of [{ key: 'z', ctrlKey: true }, { key: 'Delete' }]) {
      draw(1);
      fireEvent.keyDown(field(), key);
      await saved();
      expect(annotations[5]).toEqual([]);
      expect(field()).toBeNull();
    }
    expect(on_page).not.toHaveBeenCalled();
    draw(1);
    // the field's own undo, once there's a text
    type('ca', null);
    fireEvent.keyDown(field(), { key: 'z', ctrlKey: true });
    expect(field()).toHaveValue('ca');
    fireEvent.keyDown(field(), { key: 'PageDown' });
    expect(on_page).toHaveBeenCalledOnce();
    window.removeEventListener('keydown', on_page);
    fireEvent.keyDown(field(), { key: 'Escape' });
    await saved();
  });

  test('typing replaces the label, commas make several; Tab goes to why', async () => {
    const { annotations } = await open(serve({ 5: [annotation(9, { labels: ['day', 'wet'], description: 'Two\nlines' })] }));
    act(() => { viewer().onRegionEdit(9); });
    expect(field()).toHaveValue('day, wet');
    // untouched, nothing changes: not even a description of several lines
    fireEvent.keyDown(field(), { key: 'Enter' });
    act(() => { viewer().onRegionEdit(9); });
    fireEvent.change(field(), { target: { value: 'night, snow' } });
    fireEvent.keyDown(field(), { key: 'Tab' });
    const why = within(screen.getByRole('group', { name: 'Label the region' })).getByRole('textbox', { name: 'Description' });
    act(() => why.focus());
    fireEvent.change(why, { target: { value: 'The halo' } });
    fireEvent.keyDown(why, { key: 'Enter' });
    await saved();
    expect(annotations[5][0]).toMatchObject({ labels: ['night', 'snow'], description: 'The halo', version: 2 });
  });

  test("suggestions: last used; else what's typed, new or not, then the labels that start with it, that Tab completes", () => {
    const at_hand = { keys: ['car', 'cargo bike', 'person'], recent: ['person'], known: [{ label: 'scar', count: 2 }] };
    const names = typed => suggest(typed, at_hand).options.map(o => o.is_new ? `+${o.label}` : o.label);
    expect(names('')).toEqual(['person', 'car', 'cargo bike', 'scar']);
    expect(names('car')).toEqual(['car', 'cargo bike', 'scar']);
    expect(names('ca')).toEqual(['+ca', 'car', 'cargo bike', 'scar']);
    expect(suggest('ca', at_hand).completes).toBe(1);
    expect(suggest('car', at_hand).completes).toBeNull();
    // in the middle of a label isn't what people meant
    expect(suggest('sca', { ...at_hand, known: [{ label: 'a scar', count: 1 }] }).completes).toBeNull();
    expect(names('CAR')).toEqual(['car', 'cargo bike', 'scar']);
  });
});

describe('the keys 1-9', () => {
  test("the set's labels; of the region selected, else of the next ones, drawn with it", async () => {
    const { annotations } = await open(serve({ 5: [annotation(9)] }, { labels: ['car', 'truck'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    act(() => { viewer().onRegionSelect(9); });
    let used;
    act(() => { used = viewer().onRegionLabelKey(2); });
    expect(used).toBe(true);
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck']);
    act(() => { used = viewer().onRegionLabelKey(3); });
    expect(used).toBe(false);
    // pressed again to be sure: it stays
    act(() => { viewer().onRegionLabelKey(2); });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck']);

    act(() => { viewer().onRegionSelect(null); });
    act(() => { viewer().onRegionLabelKey(1); });
    expect(viewer()).toMatchObject({ drawing: true, drawingLabel: { text: 'car' } });
    draw(1);
    // nothing to type, nothing in the way of the next one, and the next key is for the next ones
    expect(field()).toBeNull();
    expect(screen.queryByRole('button', { name: 'Delete the region' })).toBeNull();
    act(() => { viewer().onRegionLabelKey(2); });
    draw(50);
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck', 'car', 'truck']);
    // clicked, it's the one that changes
    const last = annotations[5].at(-1).id;
    act(() => { viewer().onRegionSelect(last); });
    act(() => { viewer().onRegionLabelKey(1); });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck', 'car', 'car']);
  });

  test('of the regions ticked on this input, that Delete deletes too', async () => {
    const { annotations } = await open(serve({ 5: [annotation(9), annotation(10), annotation(11)] }, { labels: ['car'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    act(() => { viewer().onRegionToggle(9); });
    act(() => { viewer().onRegionToggle(10); });
    act(() => { viewer().onRegionLabelKey(1); });
    await waitFor(() => expect(labels_of(annotations[5])).toEqual(['car', 'car', 'day']));
    expect(viewer().drawing).toBe(false);
    act(() => { editor.current.removeTicked(); });
    await waitFor(() => expect(annotations[5].map(f => f.id)).toEqual([11]));
    expect(editor.current.removeTicked()).toBe(false);
  });

  test('of those ticked, twice before the server answers, then Delete twice: each is done, once', async () => {
    const { annotations, calls } = await open(serve({ 5: [annotation(9), annotation(10)] }, { labels: ['car', 'truck'] }));
    await screen.findByRole('button', { name: /2\s*truck/ });
    act(() => { viewer().onRegionToggle(9); });
    act(() => { viewer().onRegionToggle(10); });
    act(() => { viewer().onRegionLabelKey(1); });
    expect(editor.current.annotations.map(a => a.labels)).toEqual([['car'], ['car']]);
    act(() => { viewer().onRegionLabelKey(2); });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck', 'truck']);
    act(() => { editor.current.removeTicked(); });
    expect(editor.current.annotations).toEqual([]);
    expect(editor.current.removeTicked()).toBe(false);
    await saved();
    expect(calls.filter(c => c.method === 'DELETE')).toHaveLength(2);
    // the last three things, one by one
    act(() => { editor.current.undoLast(); });
    await saved();
    expect(editor.current.annotations.map(a => a.labels)).toEqual([['truck'], ['truck']]);
    act(() => { editor.current.undoLast(); });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['car', 'car']);
  });

  test('a digit in the field: a label, or the start of one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { annotations } = await open(serve({}, { labels: ['car', 'truck', 'bus', 'bike', 'tram'] }));
    await screen.findByRole('button', { name: /5\s*tram/ });
    const digit = key => {
      fireEvent.keyDown(field(), { key });
      fireEvent.change(field(), { target: { value: key } });
    };
    // nothing comes next: its label
    draw(1);
    digit('5');
    expect(field()).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(600));
    expect(field()).toBeNull();
    // something does: a text
    draw(50);
    digit('5');
    fireEvent.keyDown(field(), { key: '0' });
    type('50 Hz hum', null);
    await act(() => vi.advanceTimersByTimeAsync(600));
    fireEvent.keyDown(field(), { key: 'Enter' });
    // a letter is a key of the viewer
    const on_page = vi.fn();
    window.addEventListener('keydown', on_page);
    draw(100);
    digit('2');
    fireEvent.keyDown(field(), { key: 'j' });
    expect(field()).toBeNull();
    expect(on_page).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ key: 'j' }));
    window.removeEventListener('keydown', on_page);
    // drawn over before the wait is over
    draw(150);
    digit('1');
    draw(200);
    fireEvent.keyDown(field(), { key: 'Escape' });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['tram', '50 Hz hum', 'truck', 'car', '']);
  });

  test('moved with its temporary id, once it has the one of the server', async () => {
    const { annotations } = await open(serve({}));
    let id;
    act(() => { id = viewer().onRegionCreate({ x: 1, y: 0, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    fireEvent.keyDown(field(), { key: 'Escape' });
    await saved();
    expect(viewer().editableRegions[0].id).not.toBe(id);
    act(() => { viewer().onRegionChange(id, { x: 7, y: 0, w: 20, h: 20 }); });
    await saved();
    expect(annotations[5][0].region.x).toBe(7);
  });

  test('colors by label: each key has its own', async () => {
    await open(serve({ 5: [annotation(9), annotation(10, { labels: ['car'] })] }, { labels: ['car', 'day'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    const colors = () => viewer().editableRegions.map(region => region.color);
    expect(new Set(colors()).size).toBe(1);
    fireEvent.click(within(screen.getByRole('group', { name: 'Color the regions by' })).getByRole('button', { name: 'Label' }));
    expect(new Set(colors()).size).toBe(2);
  });

  test("a label used takes the next free key, and they don't move; people choose them", async () => {
    const { annotations } = await open(serve({}, { labels: ['car', 'truck'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    draw(1);
    type('bus');
    expect(editor.current.label_keys.keys).toEqual(['car', 'truck', 'bus']);
    draw(50);
    // on an empty field, a key is its label
    fireEvent.keyDown(field(), { key: '2' });
    // at once, without waiting for other digits
    fireEvent.keyDown(field(), { key: 'Enter' });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['bus', 'truck']);
    expect(editor.current.label_keys.keys).toEqual(['car', 'truck', 'bus']);
    expect(usePrefsStore.getState().annotationLabels).toEqual({ 2: ['car', 'truck', 'bus'] });
    fireEvent.click(screen.getByRole('button', { name: 'Choose the labels on the keys 1 to 9' }));
    const chosen = (await screen.findByRole('textbox', { name: /^Labels on the keys/ })).closest('.bp6-tag-input');
    fireEvent.click(within(chosen).getAllByRole('button', { name: /Remove/ })[0]);
    expect(editor.current.label_keys.keys).toEqual(['truck', 'bus']);
  });
});

describe('drawing goes on, copies, undo and redo', () => {
  test('the next input is still drawn on, with the same label; nothing is selected', async () => {
    const { show } = await open(serve({}, { labels: ['car'] }));
    await screen.findByRole('button', { name: /1\s*car/ });
    act(() => { viewer().onRegionLabelKey(1); });
    draw(1);
    act(() => show(photo(6)));
    await waitFor(() => expect(viewer()).toMatchObject({ drawing: true, drawingLabel: { text: 'car' }, selectedRegion: null }));
    act(() => { viewer().onDrawingChange(false); });
    expect(viewer()).toMatchObject({ drawing: false, drawingLabel: null });
  });

  test('Ctrl+C, Ctrl+V: a bit further here, at the same place on another input, inside it', async () => {
    const { annotations, show } = await open(serve({ 5: [annotation(9, { region: { type: 'bbox', x: 900, y: 20, w: 100, h: 40, image_width: 1000, image_height: 500 } })] }));
    act(() => { viewer().onRegionCopy(9); });
    let pasted;
    act(() => { pasted = viewer().onRegionPaste({}); });
    expect(pasted).toBe(true);
    await saved();
    expect(annotations[5].at(-1)).toMatchObject({ labels: ['day'], region: { x: 900, y: 37, w: 100 } });
    act(() => show(photo(6, { image_width: 800 })));
    await waitFor(() => expect(editor.current.input.id === 6 && editor.current.can_draw && !editor.current.isPending).toBe(true));
    act(() => { viewer().onRegionPaste({}); });
    await saved();
    expect(annotations[6][0]).toMatchObject({ labels: ['day'], region: { x: 700, y: 20, w: 100, image_width: 800 } });
    expect(editor.current.selected).toBe(annotations[6][0].id);
  });

  test('the regions of the previous input, once, undone together', async () => {
    const { annotations } = await open(serve({ 4: [annotation(1), annotation(2, { labels: ['night'], region: { type: 'bbox', x: 0, y: 0, w: 5, h: 5 } })] }));
    await act(() => editor.current.copyFrom(photo(4)));
    await saved();
    expect(labels_of(annotations[5])).toEqual(['day', 'night']);
    await act(() => editor.current.copyFrom(photo(4)));
    expect(annotations[5]).toHaveLength(2);
    expect(screen.queryByRole('status', { name: /already/ })).toBeNull();
    await act(async () => { await viewer().onUndo(); });
    await saved();
    expect(annotations[5]).toHaveLength(0);
    await act(async () => { await viewer().onRedo(); });
    await saved();
    expect(annotations[5]).toHaveLength(2);
  });

  test('undone, then done again: a drawing, its label, a move, a delete. Something new forgets what was undone', async () => {
    const { annotations } = await open(serve({}));
    draw(1);
    type('car');
    await saved();
    const { id } = annotations[5][0];
    act(() => { viewer().onRegionChange(id, { x: 70, y: 0, w: 20, h: 20 }, { reason: 'move' }); });
    act(() => { viewer().onRegionDelete(id); });
    await saved();
    const state = () => annotations[5].map(f => [f.labels.join(), f.region.x]);
    const seen = [state()];
    for (let i = 0; i < 3; i++) {
      await act(async () => { await viewer().onUndo(); });
      await saved();
      seen.push(state());
    }
    // a region and the label typed when it's drawn are one thing
    expect(seen).toEqual([[], [['car', 70]], [['car', 1]], []]);
    expect(editor.current.said.message).toBe('Undone: added car');
    for (let i = 0; i < 3; i++) {
      await act(async () => { await viewer().onRedo(); });
      await saved();
      expect(state()).toEqual(seen[2 - i]);
    }
    await act(async () => { await viewer().onUndo(); });
    draw(200);
    await saved();
    const before = annotations[5].length;
    await act(async () => { await viewer().onRedo(); });
    expect(annotations[5]).toHaveLength(before);
  });

  test('a copy next to it: Alt+drag, Ctrl+D', async () => {
    const { annotations } = await open(serve({ 5: [annotation(9, { description: 'Look here' })] }));
    act(() => { viewer().onRegionDuplicate(9, { x: 40, y: 20, w: 30, h: 40 }); });
    await saved();
    expect(annotations[5][1]).toMatchObject({ labels: ['day'], description: 'Look here', region: { x: 40 } });
  });

  test('pointed at in the list: in the viewer too, and the other way round', async () => {
    await open(serve({ 5: [annotation(9)] }));
    const item = screen.getByRole('button', { name: /^day/ });
    fireEvent.mouseEnter(item);
    expect(viewer().hoveredRegion).toBe(9);
    fireEvent.mouseLeave(item);
    expect(viewer().hoveredRegion).toBeNull();
  });
});

describe('in time: sounds and videos', () => {
  const sound = photo(5, { path: 'wind.wav', name: 'wind.wav', image_width: null, image_height: null });
  test('an interval of a sound: saved in seconds, edited as times', async () => {
    const { annotations, calls } = await open(serve({}), { input: sound, media: 'audio' });
    act(() => { viewer().onRegionCreate({ start: 12.4, end: 15 }); });
    type('wind');
    await saved();
    expect(calls[0].body.region).toEqual({ type: 'interval', start: 12.4, end: 15 });
    expect(viewer().editableRegions[0]).toMatchObject({ start: 12.4, end: 15, label: 'wind', readOnly: false });
    expect(viewer().editableRegions[0]).not.toHaveProperty('x');
    const end = screen.getByRole('textbox', { name: 'end (time)' });
    fireEvent.change(end, { target: { value: '0:16.5' } });
    fireEvent.keyDown(end, { key: 'Enter' });
    await saved();
    expect(annotations[5][0].region).toMatchObject({ start: 12.4, end: 16.5 });
    fireEvent.change(end, { target: { value: '3' } });
    fireEvent.keyDown(end, { key: 'Enter' });
    expect(screen.getByText('The end is after the start')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /wind.*0:12\.4–0:16\.5/ })).toBeInTheDocument();
  });

  test('times are in the file, on its frames; pasted at another time, a box stays where it is', async () => {
    const { annotations } = await open(serve({ 5: [annotation(9, { region: { type: 'interval', x: 10, y: 20, w: 30, h: 40, image_width: 1000, image_height: 500, start: 1, end: 3 } })] }), { input: photo(5, { path: 'a.mp4', name: 'a.mp4', image_width: 1000, image_height: 500 }), media: 'video' });
    act(() => { viewer().onMedia({ duration: 10, snap: time => Math.round(time * 4) / 4, frameAt: time => Math.round(time * 4) }); });
    act(() => { viewer().onRegionSelect(9); });
    expect(screen.getByText('Frames 4 to 11')).toBeInTheDocument();
    const end = screen.getByRole('textbox', { name: 'end (time)' });
    fireEvent.change(end, { target: { value: '25' } });
    fireEvent.keyDown(end, { key: 'Enter' });
    expect(screen.getByText('The video ends at 0:10')).toBeInTheDocument();
    await saved();
    expect(annotations[5][0].region.end).toBe(10);
    fireEvent.change(end, { target: { value: '3.1' } });
    fireEvent.keyDown(end, { key: 'Enter' });
    await saved();
    expect(annotations[5][0].region.end).toBe(3);
    act(() => { viewer().onRegionCopy?.(9); });
    act(() => { viewer().onRegionPaste({ time: 9 }); });
    await saved();
    expect(annotations[5][1].region).toMatchObject({ x: 10, y: 20, start: 8, end: 10 });
  });

  test('marked while listening: no field to type in', async () => {
    await open(serve({}), { input: sound, media: 'audio' });
    act(() => { viewer().onRegionCreate({ start: 1, end: 2, by: 'keys' }); });
    expect(field()).toBeNull();
    expect(editor.current.selected).not.toBeNull();
    await saved();
  });

  test("a box of a video for a time, in the video's pixels, even when its size wasn't known", async () => {
    const { calls } = await open(serve({}), { input: photo(5, { path: 'a.mp4', image_width: null, image_height: null }), media: 'video' });
    act(() => { viewer().onRegionCreate({ x: 1, y: 2, w: 3, h: 4, imageWidth: 640, imageHeight: 480, start: 1, end: 2 }); });
    await saved();
    expect(calls[0].body.region).toEqual({ type: 'interval', x: 1, y: 2, w: 3, h: 4, image_width: 640, image_height: 480, start: 1, end: 2 });
  });
});

// What's sent waits for go()
const held = async (server, options) => {
  const view = await open(server, options);
  const answer = vi.mocked(fetch).getMockImplementation();
  let go;
  const wait = new Promise(resolve => { go = resolve; });
  vi.mocked(fetch).mockImplementation(async (url, init) => { if ((init?.method ?? 'GET') !== 'GET') await wait; return answer(url, init); });
  return { ...view, go };
};

describe('going fast', () => {
  it('Ctrl+Z twice at once after a delete: it is back, then where it was', async () => {
    const { annotations } = await open(serve({ 5: [annotation(1)] }));
    act(() => { viewer().onRegionChange(1, { x: 50, y: 20, w: 30, h: 40 }); });
    act(() => { viewer().onRegionDelete(1); });
    await saved();
    act(() => { editor.current.undoLast(); editor.current.undoLast(); });
    await saved();
    expect(annotations[5].map(f => [f.id, f.region.x])).toEqual([[1, 10]]);
    expect(editor.current.annotations.map(a => a.x)).toEqual([10]);
    expect(toaster.show).not.toHaveBeenCalled();
  });

  it('Ctrl+Shift+V twice: the regions of the previous input are there once', async () => {
    const { annotations } = await open(serve({ 4: [annotation(1, { input_id: 4 })], 5: [] }));
    await act(async () => { await Promise.all([editor.current.copyFrom(photo(4)), editor.current.copyFrom(photo(4))]); });
    await saved();
    expect(annotations[5]).toHaveLength(1);
  });

  it("the previous input's regions as people left them, before the server has them", async () => {
    const server = serve({ 4: [annotation(1, { input_id: 4 }), annotation(2, { input_id: 4, labels: ['gone'] })], 5: [] });
    const { show, go } = await held(server, { input: photo(4) });
    act(() => { viewer().onRegionChange(1, { x: 77, y: 20, w: 30, h: 40 }); });
    act(() => { viewer().onRegionDelete(2); });
    show(photo(5));
    await waitFor(() => expect(editor.current.can_draw).toBe(true));
    await act(async () => { await editor.current.copyFrom(photo(4)); });
    go();
    await saved();
    expect(server.annotations[5].map(f => [f.labels.join(), f.region.x])).toEqual([['day', 77]]);
  });

  it('many at once, undone and done again before the server answers', async () => {
    const server = serve({ 5: [annotation(9), annotation(10)] }, { labels: ['car', 'truck'] });
    const { annotations, go } = await held(server);
    await screen.findByRole('button', { name: /2\s*truck/ });
    const shown = () => editor.current.annotations.map(a => a.labels.join());
    act(() => { editor.current.label(9, { labels: ['bus'] }); });
    act(() => { viewer().onRegionToggle(9); viewer().onRegionToggle(10); });
    act(() => { viewer().onRegionLabelKey(1); });
    expect(shown()).toEqual(['car', 'car']);
    act(() => { editor.current.undoLast(); });
    expect(shown()).toEqual(['bus', 'day']);
    act(() => { editor.current.redoLast(); });
    expect(shown()).toEqual(['car', 'car']);
    act(() => { editor.current.undoLast(); });
    act(() => { editor.current.undoLast(); });
    expect(shown()).toEqual(['day', 'day']);
    go();
    await saved();
    expect(labels_of(annotations[5])).toEqual(['day', 'day']);
    // something new on both: what was undone is forgotten
    act(() => { viewer().onRegionLabelKey(2); });
    await saved();
    await act(async () => { await editor.current.redoLast(); });
    await saved();
    expect(labels_of(annotations[5])).toEqual(['truck', 'truck']);
  });

  it('the viewer closed and opened again while a region is being saved: it can still be changed', async () => {
    const server = serve({ 5: [] });
    const { unmount, queryClient, go } = await held(server);
    const id = draw(0);
    unmount();
    renderWithProviders(<Harness input={photo(5)}/>, { user: alice, siteConfig: {}, queryClient });
    await waitFor(() => expect(editor.current.annotations.map(a => a.id)).toEqual([id]));
    act(() => { editor.current.label(id, { labels: ['car'] }); });
    go();
    await saved();
    await waitFor(() => expect(labels_of(server.annotations[5])).toEqual(['car']));
    expect(editor.current.annotations.map(a => a.labels)).toEqual([['car']]);
  });

  it('another field clicked while a label is typed: the label is saved, and the field keeps the focus', async () => {
    const { annotations } = await open(serve({ 5: [] }));
    draw(0);
    type('car', null);
    vi.spyOn(document, 'hasFocus').mockReturnValue(true);
    const other = screen.getAllByRole('textbox').find(element => !element.closest('[data-label-field]'));
    act(() => other.focus());
    await waitFor(() => expect(field()).toBeNull());
    await saved();
    await waitFor(() => expect(labels_of(annotations[5])).toEqual(['car']));
    // the region has its id now: it's still the same field
    expect(document.activeElement).toBe(other);
  });
});
