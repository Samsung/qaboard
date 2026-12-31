/**
 * The Inputs viewer's annotations (docs/design/annotations.md): the panel, and what the image viewer calls
 * (useAnnotationEditor's `viewer` props: onRegionCreate, onRegionChange, onRegionDelete). Optimistic changes, 409s,
 * Undo, typed edits saved on Enter, blur or when the panel goes away. Also the Inputs page's filters, and where a
 * collection's version saved from code came from. The API layer's tests: annotationsApi.test.js.
 * Run with: cd webapp && npm test -- annotations
 */
import { useEffect } from 'react';
import { screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { RouteMatch, history } from '../../routing/router';
import { route_paths } from '../../routing/route_paths';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { useAnnotationEditor } from '../useAnnotationEditor';
import { usePrefsStore } from '../../stores/prefs';
import { synced_keys } from '../../stores/prefsSync';
import { AnnotationsPanel } from '../AnnotationsPanel';
import InputsPage from '../InputsPage';

// the image viewer needs a canvas, that jsdom doesn't have: inputPicture.test.jsx checks what it's given
vi.mock('../InputImage', () => ({ default: () => null }));


const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice A' };
const the_input = { id: 5, database: '/data', path: 'night/a.png', name: 'a.png', image_width: 1000, image_height: 500, runs: 1 };
const bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
// sets as the server sends them: bob's, that everyone edits
const group = (id, fields = {}) => ({ id, name: `g${id}`, description: '', visibility: 'everyone', project: null, editors: 'everyone', mine: false, can_edit: true, can_share: false, created_by: bob, archived: false, inherited: false, count: 0, ...fields });
// a box, as the app shows it: the server sends it as an annotation (to_annotation)
const annotation = (id, fields = {}) => ({
  id, group: 1, input: 5, x: 10, y: 20, w: 30, h: 40, image_width: 400, image_height: 300, labels: ['day'], description: '', method: 'manual',
  version: 1, can_edit: true, created_by: { id: 2, user_name: 'bob', full_name: 'Bob B' }, created_at: '2026-11-01T10:00:00Z', ...fields,
});
const to_annotation = ({ group: set_id, input: input_id, x, y, w, h, image_width, image_height, labels, description, color, ...rest }) => ({
  ...rest, set_id, input_id, region: { x, y, w, h, ...(image_width ? { image_width, image_height } : {}) },
  labels, description: description ?? '', color: color ?? null,
});
// what a POST or PATCH of an annotation sends, as a box's fields
const from_body = ({ set, region, labels, description, color, attributes }) => ({
  ...(set !== undefined ? { group: set } : {}), ...region, ...(labels ? { labels } : {}),
  ...(description !== undefined ? { description } : {}), ...(color !== undefined ? { color } : {}), ...(attributes ? { attributes } : {}),
});
const of_alice = { mine: true, can_share: true, editors: 'creator', created_by: { id: 1, user_name: 'alice', full_name: 'Alice A' } };
const closed = { can_edit: false, editors: 'creator' };
const groups = [group(1, { name: 'isp/defects' }), group(2, { name: 'sandbox', visibility: 'personal', ...of_alice }), group(4, { name: 'theirs', ...closed })];

// Answers the API calls (the longest matching prefix; a function answers [status, body]), and records them
const stubApi = (answers = {}) => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ url, method, body });
    const key = Object.keys(answers).sort((a, b) => b.length - a.length).find(k => `${method} ${url}`.startsWith(k));
    const answer = key ? answers[key] : {};
    // a function may answer later: a promise
    const [status, data] = typeof answer === 'function' ? await answer(url, body) : [200, answer];
    return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
};

// The server: a PATCH saves the next version, a POST makes annotation 11
const server = (overrides = {}) => ({
  'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(9)), to_annotation(annotation(10, { group: 4, labels: ['theirs'], can_edit: false }))], sets: groups },
  'GET /api/v1/annotation-sets': { sets: groups, can_create: true, own_set_name: 'alice/annotations' },
  'POST /api/v1/inputs/5/annotations': (url, body) => [201, to_annotation(annotation(11, { labels: [], ...from_body(body) }))],
  'PATCH /api/v1/annotations/9': (url, body) => [200, to_annotation(annotation(9, { ...from_body(body), version: body.version + 1 }))],
  'DELETE /api/v1/annotations/9': () => [200, to_annotation(annotation(9, { deleted_at: '2026-11-26T10:00:00Z', version: 2 }))],
  'POST /api/v1/annotations/9/restore': () => [200, to_annotation(annotation(9, { version: 3 }))],
  'POST /api/v1/annotation-sets': (url, body) => [201, group(7, { ...of_alice, ...body, project: body.visibility === 'project' ? body.project : null })],
  'GET /api/v1/annotation-sets/1/labels': { labels: [{ label: 'night', count: 4 }] },
  ...overrides,
});

// The panel, and what the image viewer would call (`editor.current`)
const editor = { current: null };
const Harness = ({ input }) => {
  const state = useAnnotationEditor({ project: 'p', input });
  useEffect(() => { editor.current = state; });
  return <AnnotationsPanel editor={state}/>;
};
const renderPanel = (answers = server(), input = the_input) => {
  const calls = stubApi(answers);
  const view = renderWithProviders(<Harness input={input}/>, { user: alice, siteConfig: {} });
  return { calls, ...view };
};
const sent = (calls, method) => calls.filter(c => c.method === method);
const last_toast = () => vi.mocked(toaster.show).mock.calls.at(-1)?.[0];

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(toaster.show).mockClear();
  window.localStorage.clear();
  editor.current = null;
  // which sets show is a persisted preference: a test that hides one doesn't hide it for the next
  usePrefsStore.setState({ annotationGroups: {}, annotationDrawInto: {} });
});


describe('the Annotations panel', () => {
  test('lists the annotations by set; selecting one shows its rectangle, labels and how it was made', async () => {
    renderPanel();
    // theirs first: a set of their own shows without annotations, others' only with some
    expect(await screen.findByRole('list', { name: 'Your sets' })).toHaveTextContent(/^sandbox.*0$/);
    const list = screen.getByRole('list', { name: "Others' sets" });
    expect(within(list).getByText('isp/defects')).toBeInTheDocument();
    // whose they are
    expect(within(list).getAllByText('by Bob B')).toHaveLength(2);
    expect(within(list).getByText('theirs', { selector: '.qa-group-name' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^day/ }));
    const details = screen.getByRole('region', { name: 'Selected annotation' });
    expect(within(details).getByRole('textbox', { name: 'x (pixels)' })).toHaveValue('10');
    expect(within(details).getByRole('textbox', { name: 'h (pixels)' })).toHaveValue('40');
    expect(within(details).getByText('Drawn by hand')).toBeInTheDocument();
    expect(within(details).getByText(/^Bob B, /)).toBeInTheDocument();
    // the viewer gets them as editable regions, the read-only set's without handles
    expect(editor.current.viewer.editableRegions.map(r => [r.id, r.readOnly])).toEqual([[9, false], [10, true]]);
    expect(editor.current.viewer.selectedRegion).toBe(9);
  });

  test('the list scrolls to the region selected in the viewer', async () => {
    const scrolled = vi.fn();
    const before = Element.prototype.scrollIntoView;
    // like Chrome, that returns a promise: it isn't what the effect cleans up
    Element.prototype.scrollIntoView = function (options) { scrolled(this.textContent, options); return Promise.resolve(); };
    try {
      renderPanel();
      await screen.findByRole('button', { name: /^day/ });
      expect(scrolled).not.toHaveBeenCalled();
      act(() => editor.current.viewer.onRegionSelect(9));
      expect(scrolled).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/^day/), { block: 'nearest' });
      fireEvent.click(screen.getByRole('button', { name: 'Unselect (Esc)' }));
      expect(screen.queryByRole('region', { name: 'Selected annotation' })).not.toBeInTheDocument();
    } finally {
      Element.prototype.scrollIntoView = before;
    }
  });

  test('hiding a set hides its annotations in the viewer', async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Show theirs' }));
    expect(editor.current.viewer.editableRegions.map(r => r.id)).toEqual([9]);
    // the others' all at once: remembered
    fireEvent.click(screen.getByRole('button', { name: "Hide all the others' sets" }));
    expect(editor.current.viewer.editableRegions).toEqual([]);
    expect(usePrefsStore.getState().annotationGroups.qaboard).toEqual({ 1: false, 4: false });
    fireEvent.click(screen.getByRole('button', { name: "Show all the others' sets" }));
    expect(editor.current.viewer.editableRegions.map(r => r.id)).toEqual([9, 10]);
  });

  test('typed coordinates are saved on Enter, with the version they change', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const x = screen.getByRole('textbox', { name: 'x (pixels)' });
    fireEvent.change(x, { target: { value: '15' } });
    fireEvent.keyDown(x, { key: 'Enter' });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0]).toMatchObject({ url: '/api/v1/annotations/9', body: { region: { x: 15 }, version: 1 } });
    // the version it saved: the next change starts from it
    fireEvent.change(x, { target: { value: '16' } });
    fireEvent.blur(x);
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(2));
    expect(sent(calls, 'PATCH')[1].body).toEqual({ region: { x: 16 }, version: 2, project: 'p' });
  });

  test('kept inside the image, and nothing silly is saved', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const w = screen.getByRole('textbox', { name: 'w (pixels)' });
    fireEvent.change(w, { target: { value: 'wide' } });
    fireEvent.keyDown(w, { key: 'Enter' });
    expect(w).toHaveAttribute('aria-invalid', 'true');
    // Esc puts back what was there
    fireEvent.keyDown(w, { key: 'Escape' });
    expect(w).toHaveValue('30');
    fireEvent.change(w, { target: { value: '5000' } });
    fireEvent.keyDown(w, { key: 'Enter' });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    // the image is 400 wide
    expect(sent(calls, 'PATCH')[0].body).toEqual({ region: { x: 0, w: 400 }, version: 1, project: 'p' });
    expect(screen.getByRole('status')).toHaveTextContent('Kept inside the image');
  });

  test('a typed edit is saved when the annotation is unselected, not lost', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'y (pixels)' }), { target: { value: '21' } });
    act(() => { editor.current.setSelected(null); });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ region: { y: 21 }, version: 1, project: 'p' });
  });

  test('labels: added with Enter, autocompleted from the set; the first is the key', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const labels = screen.getByRole('combobox', { name: 'Labels' });
    fireEvent.change(labels, { target: { value: 'night' } });
    fireEvent.keyDown(labels, { key: 'Enter' });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ labels: ['day', 'night'], version: 1, project: 'p' });
    await waitFor(() => expect(calls.some(c => c.url.startsWith('/api/v1/annotation-sets/1/labels'))).toBe(true));
  });

  test('a description: saved when the field loses the focus, with the labels as saved', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const description = screen.getByRole('textbox', { name: 'Description' });
    fireEvent.change(description, { target: { value: ' banding in the sky ' } });
    fireEvent.blur(description);
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ description: 'banding in the sky', version: 1, project: 'p' });
  });

  test("Esc keeps the description, and leaves it (bug: what was typed was lost)", async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const description = screen.getByRole('textbox', { name: 'Description' });
    act(() => { description.focus(); });
    fireEvent.change(description, { target: { value: 'banding in the sky' } });
    fireEvent.keyDown(description, { key: 'Escape' });
    expect(description).not.toHaveFocus();
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toMatchObject({ description: 'banding in the sky' });
    // numbers are put back
    const x = screen.getByRole('textbox', { name: 'x (pixels)' });
    act(() => { x.focus(); });
    fireEvent.change(x, { target: { value: '99' } });
    fireEvent.keyDown(x, { key: 'Escape' });
    expect(x).not.toHaveFocus();
    expect(x).toHaveValue('10');
    expect(sent(calls, 'PATCH')).toHaveLength(1);
  });

  test("a label added, or Esc: the keys are the viewer's again (bug: R wrote an r in the labels)", async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const labels = screen.getByRole('combobox', { name: 'Labels' });
    act(() => { labels.focus(); });
    fireEvent.change(labels, { target: { value: 'night, street' } });
    fireEvent.keyDown(labels, { key: 'Enter' });
    expect(labels).not.toHaveFocus();
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toMatchObject({ labels: ['day', 'night', 'street'] });
    act(() => { labels.focus(); });
    fireEvent.keyDown(labels, { key: 'Escape' });
    expect(labels).not.toHaveFocus();
    // Esc doesn't unselect the box: that's the next one
    expect(editor.current.selected).toBe(9);
  });

  test("someone else's box that one may edit: whose it is, and who the changes are for", async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    expect(screen.getByRole('region', { name: 'Selected annotation' })).toHaveTextContent("In Bob B's set: your changes are for everyone who sees it.");
  });

  test("a color of its own, else its set's; the set's in its settings", async () => {
    const { calls } = renderPanel(server({ 'PATCH /api/v1/annotation-sets/2': (url, body) => [200, group(2, { name: 'sandbox', ...of_alice, ...body })] }));
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    const colors = within(screen.getByRole('region', { name: 'Selected annotation' })).getByRole('group', { name: /^Color/ });
    expect(within(colors).getByRole('button', { name: 'Automatic' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(colors).getByRole('button', { name: 'Pink' }));
    await waitFor(() => expect(editor.current.viewer.editableRegions[0].color).toBe('#f5498b'));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ color: '#f5498b', version: 1, project: 'p' });
    // any other: once people picked it, not for each one they try
    const other = within(colors).getByLabelText('Another color');
    fireEvent.input(other, { target: { value: '#123456' } });
    expect(sent(calls, 'PATCH')).toHaveLength(1);
    other.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(2));
    expect(sent(calls, 'PATCH')[1].body).toEqual({ color: '#123456', version: 2, project: 'p' });

    fireEvent.click(screen.getByRole('button', { name: 'Edit the set sandbox' }));
    const dialog = await screen.findByRole('dialog', { name: /Set sandbox/ });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Green' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent(calls, 'PATCH').at(-1)).toMatchObject({ url: '/api/v1/annotation-sets/2', body: { color: '#72ca9b' } }));
  });

  test("the description of a box one can't edit is there to read", async () => {
    renderPanel(server({ 'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(10, { group: 4, labels: ['theirs'], can_edit: false, description: 'False colors on the roof:\nthe green tint should be gone' }))], sets: groups } }));
    // in the list too
    expect(await screen.findByRole('button', { name: /^theirs/ })).toHaveTextContent('False colors on the roof');
    fireEvent.click(screen.getByRole('button', { name: /^theirs/ }));
    expect(within(screen.getByRole('region', { name: 'Selected annotation' })).getByText(/the green tint should be gone/)).toBeInTheDocument();
    expect(editor.current.viewer.editableRegions[0].description).toMatch(/^False colors/);
  });

  test('moved in the viewer: shown at once, saved one after the other', async () => {
    const { calls } = renderPanel();
    await screen.findByRole('button', { name: /^day/ });
    act(() => {
      editor.current.viewer.onRegionChange(9, { x: 1, y: 2, w: 30, h: 40 }, { reason: 'move' });
      editor.current.viewer.onRegionChange(9, { x: 3, y: 2, w: 30, h: 40 }, { reason: 'nudge' });
    });
    await waitFor(() => expect(editor.current.viewer.editableRegions[0]).toMatchObject({ x: 3, y: 2 }));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(2));
    expect(sent(calls, 'PATCH').map(c => c.body)).toEqual([{ region: { x: 1, y: 2, w: 30, h: 40 }, version: 1, project: 'p' }, { region: { x: 3, y: 2, w: 30, h: 40 }, version: 2, project: 'p' }]);
    // read-only: nothing is sent
    act(() => { editor.current.viewer.onRegionChange(10, { x: 1, y: 1, w: 1, h: 1 }); });
    expect(sent(calls, 'PATCH')).toHaveLength(2);
  });

  test("409: someone changed it meanwhile. Theirs shows, and users are told what wasn't saved", async () => {
    const { calls } = renderPanel(server({
      'PATCH /api/v1/annotations/9': () => [409, { reason: 'stale_version', version: 3, error: 'Someone changed this region meanwhile', annotation: to_annotation(annotation(9, { x: 99, version: 3, updated_by: { full_name: 'Bob B' } })) }],
    }));
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    act(() => { editor.current.viewer.onRegionChange(9, { x: 1, y: 20, w: 30, h: 40 }); });
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'x (pixels)' })).toHaveValue('99'));
    expect(sent(calls, 'PATCH')).toHaveLength(1);
    expect(last_toast()).toMatchObject({ intent: 'warning', message: expect.stringMatching(/Bob B changed this region meanwhile.*the new position wasn't saved/) });
  });

  test('deleting hides it at once; Undo restores it', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    fireEvent.click(screen.getByRole('button', { name: /Delete/ }));
    expect(screen.queryByRole('button', { name: /^day/ })).toBeNull();
    await waitFor(() => expect(sent(calls, 'DELETE')).toHaveLength(1));
    expect(sent(calls, 'DELETE')[0].url).toBe('/api/v1/annotations/9?version=1&project=p');
    await waitFor(() => expect(last_toast()?.action?.text).toBe('Undo'));
    await act(async () => { await last_toast().action.onClick(); });
    expect(sent(calls, 'POST').at(-1).url).toBe('/api/v1/annotations/9/restore');
    expect(await screen.findByRole('button', { name: /^day/ })).toBeInTheDocument();
  });

  test('a move, a new size and new labels are undone like a delete: the message says what was done, Ctrl+Z in the viewer', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^day/ }));
    act(() => { editor.current.viewer.onRegionChange(9, { x: 1, y: 2, w: 30, h: 40 }, { reason: 'move' }); });
    // whose box it was
    await waitFor(() => expect(last_toast()).toMatchObject({ message: "Moved day, in Bob B's set", action: { text: 'Undo' } }));
    await act(async () => { await last_toast().action.onClick(); });
    expect(sent(calls, 'PATCH').at(-1).body).toEqual({ region: { x: 10, y: 20, w: 30, h: 40 }, version: 2, project: 'p' });
    await waitFor(() => expect(editor.current.viewer.editableRegions[0]).toMatchObject({ x: 10, y: 20 }));

    act(() => { editor.current.viewer.onRegionChange(9, { x: 10, y: 20, w: 60, h: 40 }, { reason: 'resize' }); });
    await waitFor(() => expect(last_toast()?.message).toMatch(/^Resized day/));
    const labels = screen.getByRole('combobox', { name: 'Labels' });
    fireEvent.change(labels, { target: { value: 'night' } });
    fireEvent.keyDown(labels, { key: 'Enter' });
    await waitFor(() => expect(last_toast()?.message).toMatch(/^Labels of day: \+night/));
    // the last one first, then the one before; the move was already undone
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(sent(calls, 'PATCH').at(-1).body).toMatchObject({ labels: ['day'] });
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(sent(calls, 'PATCH').at(-1).body).toMatchObject({ region: { w: 30 } });
    const count = calls.length;
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(sent(calls.slice(count), 'PATCH')).toEqual([]);
  });

  test('Ctrl+Z after a delete restores, after a drawing deletes what was drawn', async () => {
    const { calls } = renderPanel(server({ 'DELETE /api/v1/annotations/11': () => [200, to_annotation(annotation(11, { version: 2 }))] }));
    await screen.findByRole('button', { name: /^day/ });
    act(() => { editor.current.viewer.onRegionDelete(9); });
    // before the server answered: once it did
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(sent(calls, 'POST').at(-1).url).toBe('/api/v1/annotations/9/restore');
    expect(await screen.findByRole('button', { name: /^day/ })).toBeInTheDocument();

    act(() => { editor.current.viewer.onRegionCreate({ x: 10, y: 10, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    await waitFor(() => expect(editor.current.selected).toBe(11));
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(sent(calls, 'DELETE').at(-1).url).toBe('/api/v1/annotations/11?version=1&project=p');
    // undone: once more doesn't bring it back, the message does
    const count = calls.length;
    await act(async () => { await editor.current.viewer.onUndo(); });
    expect(calls.slice(count).filter(c => c.method !== 'GET')).toEqual([]);
    expect(last_toast()).toMatchObject({ message: "Deleted day, in Bob B's set", action: { text: 'Undo' } });
    // Esc is the viewer's again: nothing is selected
    await waitFor(() => expect(editor.current.captures_escape).toBe(false));
  });

  test('the Delete key in the viewer does the same; read-only annotations stay', async () => {
    const { calls } = renderPanel();
    await screen.findByRole('button', { name: /^day/ });
    act(() => { editor.current.viewer.onRegionDelete(10); });
    expect(sent(calls, 'DELETE')).toHaveLength(0);
    act(() => { editor.current.viewer.onRegionDelete(9); });
    await waitFor(() => expect(sent(calls, 'DELETE')).toHaveLength(1));
  });

  test('deleted while an earlier change is being saved: it stays deleted (bug: it came back with the change saved)', async () => {
    let saved, deleted;
    const { calls } = renderPanel(server({
      'PATCH /api/v1/annotations/9': (url, body) => new Promise(resolve => { saved = () => resolve([200, to_annotation(annotation(9, { ...from_body(body), version: 2 }))]); }),
      'DELETE /api/v1/annotations/9': () => new Promise(resolve => { deleted = () => resolve([200, to_annotation(annotation(9, { deleted_at: '2026-11-26T10:00:00Z', version: 3 }))]); }),
    }));
    await screen.findByRole('button', { name: /^day/ });
    act(() => { editor.current.viewer.onRegionChange(9, { x: 1, y: 2, w: 30, h: 40 }); });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    act(() => { editor.current.viewer.onRegionDelete(9); });
    await waitFor(() => expect(screen.queryByRole('button', { name: /^day/ })).toBeNull());
    // the move is saved: the annotation doesn't show again
    await act(async () => { saved(); });
    await waitFor(() => expect(sent(calls, 'DELETE')).toHaveLength(1));
    expect(sent(calls, 'DELETE')[0].url).toBe('/api/v1/annotations/9?version=2&project=p');
    expect(screen.queryByRole('button', { name: /^day/ })).toBeNull();
    expect(editor.current.viewer.editableRegions.map(r => r.id)).toEqual([10]);
    await act(async () => { deleted(); });
    await waitFor(() => expect(last_toast()).toMatchObject({ message: expect.stringMatching(/^Deleted day/) }));
    expect(screen.queryByRole('button', { name: /^day/ })).toBeNull();
  });

  test('only an editable selection takes the arrows (bug: a read-only one stopped them from changing inputs)', async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^theirs/ }));
    await waitFor(() => expect(editor.current.selected).toBe(10));
    expect(editor.current.selected_editable).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: /^day/ }));
    await waitFor(() => expect(editor.current.selected_editable).toBe(true));
  });

  test("on a preview, without the input's size: nothing is drawn or moved, and the panel says why", async () => {
    // a raw: the image shown is the server's 1024 px preview
    const raw = { ...the_input, path: 'night/a.raw', name: 'a.raw', image_width: null, image_height: null };
    renderPanel(server({ 'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(9, { image_width: null, image_height: null })), to_annotation(annotation(10, { group: 4, labels: ['theirs'], can_edit: false }))], sets: groups } }), raw);
    await screen.findByRole('button', { name: /^day/ });
    act(() => { editor.current.setPicture({ preview: true, rendered: false }); editor.current.viewer.onImageSize({ width: 1024, height: 512 }); });
    expect(await screen.findByText(/annotations can't be drawn on its preview/)).toBeInTheDocument();
    expect(editor.current.can_draw).toBe(false);
    expect(editor.current.viewer.onRegionCreate).toBeUndefined();
    // the annotation without its size isn't placed in the preview's pixels; the other is read-only
    expect(editor.current.viewer.editableRegions.map(r => [r.id, r.readOnly])).toEqual([[10, true]]);
    expect(screen.getByTestId('annotations-frame')).toHaveTextContent("One annotation isn’t drawn: the input's size isn't known.");
  });

  test("the first time a raw shows: its size is asked again once the server decoded it, then users draw", async () => {
    const raw = { ...the_input, path: 'night/a.raw', name: 'a.raw', image_width: null, image_height: null };
    // the server says the size only once it was asked for the preview again (it was in the browser's cache)
    let looked = false;
    const { calls } = renderPanel(server({
      'GET /api/v1/inputs/5/annotations': () => [200, { annotations: [], sets: groups, ...(looked ? { image_width: 4096, image_height: 2048 } : {}) }],
      'GET /api/v1/inputs/5/thumbnail': () => { looked = true; return [200, {}]; },
    }), raw);
    await waitFor(() => expect(editor.current.isPending).toBe(false));
    // loading: neither why it can't be drawn on, nor that users can't
    expect(screen.queryByText(/can't/)).not.toBeInTheDocument();
    act(() => { editor.current.setPicture({ preview: true, rendered: false }); editor.current.viewer.onImageSize({ width: 1024, height: 512 }); });
    await waitFor(() => expect(editor.current.can_draw).toBe(true));
    expect(editor.current.frame).toEqual({ width: 4096, height: 2048 });
    expect(calls.filter(c => c.url.includes('/thumbnail')).map(c => c.url)).toEqual(['/api/v1/inputs/5/thumbnail?project=p&size=1024']);
    expect(calls.filter(c => c.url.includes('/inputs/5/annotations'))).toHaveLength(3);
  });

  test("on a preview, with the input's size: drawn rectangles are saved in the input's pixels, the panel says which", async () => {
    const raw = { ...the_input, path: 'night/a.raw', name: 'a.raw', image_width: null, image_height: null };
    const { calls } = renderPanel(server({ 'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(9))], sets: groups, image_width: 4096, image_height: 2048 } }), raw);
    await screen.findByRole('button', { name: /^day/ });
    act(() => { editor.current.setPicture({ preview: true, rendered: false }); editor.current.viewer.onImageSize({ width: 1024, height: 512 }); });
    expect(await screen.findByTestId('annotations-frame')).toHaveTextContent("In the input's pixels, 4096×2048: shown on its 1024×512 preview, scaled.");
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Draw into' })).toHaveValue('2'));
    act(() => { editor.current.viewer.onRegionCreate({ x: 10, y: 10, w: 20, h: 20, imageWidth: 1024, imageHeight: 512 }); });
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(1));
    expect(sent(calls, 'POST')[0].body).toMatchObject({ region: { x: 40, y: 40, w: 80, h: 80, image_width: 4096, image_height: 2048 }, project: 'p' });
  });

  test('ticked regions are saved as a collection of crops: each a region of the input', async () => {
    const { calls } = renderPanel(server({
      'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(9, { public_id: 'bbbbbbbbbbbbbbbb' })), to_annotation(annotation(12, { labels: ['dusk'], image_width: null, image_height: null }))], sets: groups },
      'GET /api/v1/collections': { collections: [], can_create: true },
      'POST /api/v1/collections': (url, body) => [201, { id: 3, name: body.name, project: 'p', latest_version: 1 }],
    }));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick day' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Tick dusk' }));
    expect(screen.getByRole('group', { name: 'Ticked regions' })).toHaveTextContent('2 regions of 1 input ticked');
    fireEvent.click(screen.getByRole('button', { name: 'Save as collection' }));
    fireEvent.change(await screen.findByRole('textbox', { name: /Collection name/ }), { target: { value: 'crops/night' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(sent(calls, 'POST').filter(c => c.url === '/api/v1/collections')).toHaveLength(1));
    const { body } = sent(calls, 'POST').find(c => c.url === '/api/v1/collections');
    expect(body.inputs).toEqual([
      // the box it came from, by its public id when it has one
      { input: 5, region: { x: 10, y: 20, w: 30, h: 40, image_width: 400, image_height: 300, annotation: { id: 'bbbbbbbbbbbbbbbb' } } },
      // without its own size: the input's
      { input: 5, region: { x: 10, y: 20, w: 30, h: 40, image_width: 1000, image_height: 500, annotation: { id: 12 } } },
    ]);
    expect(body.notes).toMatch(/^Regions of night\/a.png, from the annotations of isp\/defects/);
  });

  describe('ticked on several images', () => {
    const other_input = { ...the_input, id: 6, path: 'night/b.png', name: 'b.png' };
    // mine on both images, someone else's on the second
    const annotations = { 5: [annotation(9, { group: 2, labels: ['truk'], public_id: 'aaaaaaaaaaaaaaaa' })], 6: [annotation(20, { group: 2, input: 6, labels: ['truk', 'red'] }), annotation(21, { group: 4, input: 6, labels: ['car'], can_edit: false })] };
    // the server, that keeps what's changed
    const tick_both = async () => {
      const state = Object.fromEntries(Object.values(annotations).flat().map(a => [a.id, { ...a }]));
      let next = 30;
      const of = id => [200, { annotations: Object.values(state).filter(a => a.input === id && !a.deleted_at).map(a => to_annotation(a)), sets: groups }];
      const patch = id => (url, body) => { Object.assign(state[id], from_body(body), { version: state[id].version + 1 }); return body.version === state[id].version - 1 ? [200, to_annotation(state[id])] : [409, { reason: 'stale_version', annotation: to_annotation(state[id]) }]; };
      const remove = id => () => { Object.assign(state[id], { deleted_at: '2026-12-01T10:00:00Z', version: state[id].version + 1 }); return [200, to_annotation(state[id])]; };
      const restore = id => () => { Object.assign(state[id], { deleted_at: null, version: state[id].version + 1 }); return [200, to_annotation(state[id])]; };
      const create = input => (url, body) => { const id = next++; state[id] = { ...annotation(id, { input, ...from_body(body) }), version: 1 }; return [201, to_annotation(state[id])]; };
      const answers = server({ 'GET /api/v1/inputs/5/annotations': () => of(5), 'GET /api/v1/inputs/6/annotations': () => of(6), 'POST /api/v1/inputs/5/annotations': create(5), 'POST /api/v1/inputs/6/annotations': create(6) });
      for (const id of [9, 20, 21, 30, 31, 32]) Object.assign(answers, { [`PATCH /api/v1/annotations/${id}`]: patch(id), [`DELETE /api/v1/annotations/${id}`]: remove(id), [`POST /api/v1/annotations/${id}/restore`]: restore(id) });
      const { calls, rerender } = renderPanel(answers);
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick truk' }));
      rerender(<Harness input={other_input}/>);
      return { calls, state };
    };
    const actions = () => within(screen.getByRole('group', { name: 'Ticked regions' }));
    const alive = (state, input) => Object.values(state).filter(a => !a.deleted_at && (!input || a.input === input));

    test('the ticks stay from image to image, with a count, until they are cleared', async () => {
      const { calls } = await tick_both();
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick truk, red' }));
      fireEvent.click(screen.getByRole('checkbox', { name: 'Tick car' }));
      expect(actions().getByText('3 regions of 2 inputs ticked')).toBeInTheDocument();
      fireEvent.click(actions().getByRole('button', { name: 'Save as collection' }));
      const dialog = await screen.findByRole('dialog', { name: /Save as a collection/ });
      fireEvent.change(within(dialog).getByRole('textbox', { name: /Collection name/ }), { target: { value: 'trucks' } });
      expect(within(dialog).getByRole('textbox', { name: /Notes/ })).toHaveValue('Regions of night/a.png and 1 other, from the annotations of sandbox, theirs');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
      await waitFor(() => expect(sent(calls, 'POST').find(c => c.url === '/api/v1/collections')?.body.inputs.map(i => [i.input, i.region.annotation.id])).toEqual([[5, 'aaaaaaaaaaaaaaaa'], [6, 20], [6, 21]]));
      // saved: cleared
      await waitFor(() => expect(screen.queryByRole('group', { name: 'Ticked regions' })).toBeNull());
      fireEvent.click(screen.getByRole('checkbox', { name: 'Tick car' }));
      fireEvent.click(actions().getByRole('button', { name: 'Clear' }));
      expect(screen.getByRole('checkbox', { name: 'Tick car' })).not.toBeChecked();
    });

    test('relabeled together, one undo for all', async () => {
      const { state } = await tick_both();
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick truk, red' }));
      fireEvent.click(screen.getByRole('checkbox', { name: 'Tick car' }));
      fireEvent.click(actions().getByRole('button', { name: 'Labels…' }));
      const dialog = await screen.findByRole('dialog', { name: /Labels of 2 regions/ });
      expect(dialog).toHaveTextContent("You can't change the other 1.");
      // replaced at first; here, one for another, and the others stay
      fireEvent.click(within(dialog).getByRole('radio', { name: 'Add or remove some' }));
      fireEvent.click(within(dialog).getByText('truk 2'));
      fireEvent.change(within(dialog).getByRole('textbox', { name: 'Add to all of them' }), { target: { value: 'truck' } });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Change the labels' }));
      await waitFor(() => expect([state[9].labels, state[20].labels, state[21].labels]).toEqual([['truck'], ['truck', 'red'], ['car']]));
      await waitFor(() => expect(last_toast()).toMatchObject({ message: 'Changed the labels of 2 regions', action: { text: 'Undo' } }));
      await act(async () => { await editor.current.viewer.onUndo(); });
      expect([state[9].labels, state[20].labels]).toEqual([['truk'], ['truk', 'red']]);
    });

    test('deleted together, only those one may change; undone', async () => {
      const { state } = await tick_both();
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick truk, red' }));
      fireEvent.click(screen.getByRole('checkbox', { name: 'Tick car' }));
      fireEvent.click(actions().getByRole('button', { name: 'Delete 2' }));
      await waitFor(() => expect(last_toast()).toMatchObject({ message: 'Deleted 2 regions' }));
      expect(alive(state).map(a => a.id)).toEqual([21]);
      expect(actions().getByText('1 region of 1 input ticked')).toBeInTheDocument();
      await act(async () => { await last_toast().action.onClick(); });
      expect(alive(state)).toHaveLength(3);
      expect(await screen.findByRole('checkbox', { name: 'Tick truk, red' })).toBeInTheDocument();
    });

    test('copied to the set drawn into: those that are not in it, and the copy says where it came from', async () => {
      const { state } = await tick_both();
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Tick car' }));
      fireEvent.click(actions().getByRole('button', { name: 'Copy to sandbox' }));
      await waitFor(() => expect(last_toast()).toMatchObject({ message: 'Copied 1 region' }));
      const copy = state[30];
      expect(copy).toMatchObject({ group: 2, input: 6, labels: ['car'], attributes: { copied_from: { id: 21, set: 'theirs', by: 'Bob B' } } });
      act(() => { editor.current.setSelected(30); });
      expect(await screen.findByText('Copied from theirs, by Bob B')).toBeInTheDocument();
      await act(async () => { await last_toast().action.onClick(); });
      expect(alive(state, 6).map(a => a.id)).toEqual([20, 21]);
    });
  });

  test('the set drawn into last: here, else in another project; it follows people to other browsers', async () => {
    const mine = [group(3, { name: 'a-first', ...of_alice }), group(5, { name: 'sky', public_id: 'ssssssssssssssss', ...of_alice })];
    usePrefsStore.setState({ annotationDrawInto: { '': 'ssssssssssssssss', q: '3' } });
    renderPanel(server({ 'GET /api/v1/annotation-sets': { sets: mine, can_create: true, own_set_name: 'alice/annotations' } }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Draw into' })).toHaveValue('5'));
    // drawn into without being picked: it's this project's too
    act(() => { editor.current.viewer.onRegionCreate({ x: 10, y: 10, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    expect(usePrefsStore.getState().annotationDrawInto).toEqual({ '': 'ssssssssssssssss', p: 'ssssssssssssssss', q: '3' });
    expect(synced_keys).toContain('annotationDrawInto');
  });

  test('read-only annotations: no handles, no Delete, fields disabled', async () => {
    const { calls } = renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: /^theirs/ }));
    const details = screen.getByRole('region', { name: 'Selected annotation' });
    expect(within(details).getByText('read-only')).toBeInTheDocument();
    expect(within(details).getByRole('textbox', { name: 'x (pixels)' })).toBeDisabled();
    expect(within(details).queryByRole('button', { name: /Delete/ })).toBeNull();
    // why, and what they can do: a copy in their set
    expect(details).toHaveTextContent('Only Bob B edits theirs. Copy the region to your set to change it, or ask them to let others edit theirs.');
    fireEvent.click(within(details).getByRole('button', { name: 'Copy to sandbox' }));
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(1));
    expect(sent(calls, 'POST')[0].body).toMatchObject({ set: 2, region: { x: 10, y: 20, w: 30, h: 40, image_width: 400, image_height: 300 }, labels: ['theirs'] });
    await waitFor(() => expect(editor.current.selected).toBe(11));
  });

  test('drawn rectangles go to the set picked, in the input\'s pixels, and stay selected once saved', async () => {
    const { calls } = renderPanel();
    await screen.findByRole('button', { name: /^day/ });
    // their own first, until users pick another. Then those of others that they can edit
    expect(within(screen.getByRole('combobox', { name: 'Draw into' })).getAllByRole('option').map(o => o.textContent)).toEqual(['sandbox', 'isp/defects (by Bob B)', 'New set…']);
    expect(screen.getByRole('combobox', { name: 'Draw into' })).toHaveValue('2');
    fireEvent.change(screen.getByRole('combobox', { name: 'Draw into' }), { target: { value: '1' } });
    // drawn on a preview half the size of the input
    act(() => { editor.current.viewer.onRegionCreate({ x: 10, y: 10, w: 20, h: 20, imageWidth: 500, imageHeight: 250 }); });
    // shown at once, selected
    expect(screen.getByRole('region', { name: 'Selected annotation' })).toHaveTextContent('saving…');
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(1));
    expect(sent(calls, 'POST')[0]).toMatchObject({ url: '/api/v1/inputs/5/annotations', body: { set: 1, region: { x: 20, y: 20, w: 40, h: 40, image_width: 1000, image_height: 500 }, labels: [], method: 'manual' } });
    await waitFor(() => expect(editor.current.selected).toBe(11));
    // remembered for the project
    expect(usePrefsStore.getState().annotationDrawInto.p).toBe('1');
  });

  test('"Add region": without a pointer, a box in the middle of the input to adjust', async () => {
    const { calls } = renderPanel();
    // once the sets are there: it draws into one
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Draw into' })).toHaveValue('2'));
    fireEvent.click(await screen.findByRole('button', { name: 'Add region' }));
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(1));
    expect(sent(calls, 'POST')[0].body).toMatchObject({ set: 2, region: { x: 375, y: 188, w: 250, h: 125, image_width: 1000, image_height: 500 } });
    // and to edit by its fields
    expect(await screen.findByRole('textbox', { name: 'x (pixels)' })).toHaveValue('375');
  });

  test('a change made while the rectangle is being saved follows it', async () => {
    const { calls } = renderPanel(server({ 'PATCH /api/v1/annotations/11': (url, body) => [200, to_annotation(annotation(11, { labels: [], ...from_body(body), version: body.version + 1 }))] }));
    await screen.findByRole('button', { name: /^day/ });
    let id;
    act(() => { id = editor.current.viewer.onRegionCreate({ x: 0, y: 0, w: 10, h: 10, imageWidth: 1000, imageHeight: 500 }); });
    act(() => { editor.current.viewer.onRegionChange(id, { x: 5, y: 0, w: 10, h: 10 }); });
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0]).toMatchObject({ url: '/api/v1/annotations/11', body: { region: { x: 5 }, version: 1 } });
    await waitFor(() => expect(editor.current.viewer.editableRegions.find(r => r.id === 11)).toMatchObject({ x: 5 }));
  });

  const share = (what, name) => {
    fireEvent.click(screen.getByRole('button', { name: what }));
    return screen.findByRole('menuitem', { name });
  };
  const nothing_yet = { 'GET /api/v1/inputs/5/annotations': { annotations: [], sets: [] }, 'GET /api/v1/annotation-sets': { sets: [group(1, { name: 'isp/defects' })], can_create: true, own_set_name: 'alice/annotations' } };

  test('a region refused is kept: saved in a set they can draw into, once we know which', async () => {
    let shared = true;
    const mine = group(2, { name: 'sandbox', visibility: 'personal', ...of_alice }), theirs = () => group(1, { name: 'isp/defects', ...(shared ? {} : closed) });
    const { calls } = renderPanel(server({
      'GET /api/v1/inputs/5/annotations': () => [200, { annotations: [], sets: [] }],
      'GET /api/v1/annotation-sets': () => [200, { sets: [theirs(), mine], can_create: true, own_set_name: 'alice/annotations' }],
      'POST /api/v1/inputs/5/annotations': (url, body) => body.set === 1 ? [403, { error: 'Only Bob edits isp/defects.', reason: 'not_allowed' }] : [201, to_annotation(annotation(11, { labels: [], ...from_body(body) }))],
    }));
    fireEvent.change(await screen.findByRole('combobox', { name: 'Draw into' }), { target: { value: '1' } });
    shared = false;
    const draw = x => act(() => { editor.current.viewer.onRegionCreate({ x, y: 10, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    draw(10);
    draw(50);
    await waitFor(() => expect(last_toast()?.message).toBe('Could not save 2 regions: Only Bob edits isp/defects.'));
    expect(last_toast()).toMatchObject({ timeout: 0, action: { text: 'Save in sandbox' } });
    // the panel knows too
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Draw into' })).toHaveDisplayValue('sandbox'));
    act(() => last_toast().action.onClick());
    await waitFor(() => expect(sent(calls, 'POST').slice(2).map(({ body }) => [body.set, body.region.x])).toEqual([[2, 10], [2, 50]]));
  });

  test('the first box needs no set: it goes to one of theirs, seen by everyone, and the panel says it', async () => {
    let made = false;
    const { calls } = renderPanel(server({
      ...nothing_yet,
      'GET /api/v1/annotation-sets': () => [200, { ...nothing_yet['GET /api/v1/annotation-sets'], sets: made ? [group(7, { name: 'alice/annotations', ...of_alice })] : [] }],
      'POST /api/v1/inputs/5/annotations': (url, body) => { made = true; return [201, to_annotation(annotation(body.region.x, { labels: [], ...from_body(body), group: 7 }))]; },
    }));
    // not someone else's set, even if they can edit it
    expect(await screen.findByRole('combobox', { name: 'Draw into' })).toHaveDisplayValue('alice/annotations');
    expect(screen.getByRole('button', { name: 'Everyone who can open the input sees it. Only you edit it.' })).toBeInTheDocument();
    expect(screen.getByText('Your first region makes this set.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Draw/ }));
    expect(editor.current.drawing).toBe(true);
    // two, before the server answered
    act(() => { editor.current.viewer.onRegionCreate({ x: 10, y: 10, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    act(() => { editor.current.viewer.onRegionCreate({ x: 50, y: 10, w: 20, h: 20, imageWidth: 1000, imageHeight: 500 }); });
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(2));
    expect(sent(calls, 'POST')[0].body).toMatchObject({ project: 'p', region: { x: 10 } });
    expect(sent(calls, 'POST')[0].body).not.toHaveProperty('set');
    await waitFor(() => expect(editor.current.draw_group.id).toBe(7));
    expect(editor.current.said.message).toMatch(/^Added a region( to your own set, alice\/annotations)?$/);
    expect(screen.getByRole('button', { name: 'Everyone who can open the input sees it. Only you edit it.' })).toBeInTheDocument();
    expect(usePrefsStore.getState().annotationDrawInto.p).toBe('7');
  });

  test('who sees the set they draw into, and who edits it, in two clicks; before its first box too', async () => {
    const mine = group(3, { name: 'alice/annotations', ...of_alice });
    const { calls } = renderPanel(server({
      'GET /api/v1/annotation-sets': { sets: [mine], can_create: true, own_set_name: 'alice/annotations' },
      'GET /api/v1/annotation-sets/3': { ...mine, annotators: [{ user: { id: 1, user_name: 'alice' }, count: 3 }] },
      'PATCH /api/v1/annotation-sets/3': (url, body) => [200, { ...mine, ...body }],
    }));
    await screen.findByRole('combobox', { name: 'Draw into' });
    const everyone = /Everyone who can open the input sees it/;
    fireEvent.click(await share(everyone, 'Who can edit its annotations: Everyone who sees it'));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ editors: 'everyone', project: 'p' });
    // nobody else annotated in it: nothing to ask
    fireEvent.click(await share(everyone, 'Who sees it: People on this project (p)'));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(2));
    expect(sent(calls, 'PATCH')[1].body).toEqual({ visibility: 'project', project: 'p' });
  });

  test("a set that isn't made yet: made as they choose", async () => {
    const { calls } = renderPanel(server(nothing_yet));
    await screen.findByRole('combobox', { name: 'Draw into' });
    fireEvent.click(await share(/Everyone who can open the input sees it/, 'Who sees it: People on this project (p)'));
    await waitFor(() => expect(sent(calls, 'POST')).toHaveLength(1));
    expect(sent(calls, 'POST')[0]).toMatchObject({ url: '/api/v1/annotation-sets', body: { project: 'p', name: 'alice/annotations', visibility: 'project' } });
    await waitFor(() => expect(usePrefsStore.getState().annotationDrawInto.p).toBe('7'));
  });

  test("others annotated in it: it says what they won't see before it's restricted", async () => {
    const mine = group(3, { name: 'noise/flat', ...of_alice, editors: 'everyone' });
    const { calls } = renderPanel(server({
      'GET /api/v1/annotation-sets': { sets: [mine], can_create: true, own_set_name: 'alice/annotations' },
      'GET /api/v1/annotation-sets/3': { ...mine, annotators: [{ user: { id: 1, user_name: 'alice' }, count: 3 }, { user: bob, count: 2 }] },
      'PATCH /api/v1/annotation-sets/3': (url, body) => [200, { ...mine, ...body }],
    }));
    await screen.findByRole('combobox', { name: 'Draw into' });
    fireEvent.click(await share(/sees it, and can edit its annotations/, 'Who sees it: Only me'));
    const alert = await screen.findByRole('alertdialog');
    expect(alert).toHaveTextContent("Bob B made 2 annotations in noise/flat. They won't see it anymore, nor their regions in it.");
    expect(alert).toHaveTextContent('Runs and collections that used its regions keep their copy.');
    expect(sent(calls, 'PATCH')).toEqual([]);
    fireEvent.click(within(alert).getByRole('button', { name: 'Make it only mine' }));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0].body).toEqual({ visibility: 'personal', project: 'p' });
  });

  test('a new set, seen by everyone by default; a taken name says who has it, and offers to draw in it', async () => {
    const theirs = group(9, { name: 'noise/flat' });
    const { calls } = renderPanel(server({ 'POST /api/v1/annotation-sets': () => [409, { error: 'Bob B already has a set named noise/flat, that you can edit', reason: 'name_taken', set: theirs }] }));
    await screen.findByRole('button', { name: /^day/ });
    fireEvent.change(screen.getByRole('combobox', { name: 'Draw into' }), { target: { value: '__new__' } });
    const dialog = await screen.findByRole('dialog', { name: /New set of annotations/ });
    expect(within(dialog).getByRole('radio', { name: 'Everyone who can open the input, from any project' })).toBeChecked();
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Name' }), { target: { value: 'noise/flat' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create set' }));
    expect(await within(dialog).findByText(/Bob B already has a set named noise\/flat/)).toBeInTheDocument();
    expect(sent(calls, 'POST')[0].body).toEqual({ project: 'p', name: 'noise/flat', visibility: 'everyone', editors: 'creator' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Draw into noise/flat' }));
    await waitFor(() => expect(editor.current.draw_group.id).toBe(9));
  });

  test("an archived set isn't drawn nor counted until people show it", async () => {
    const sets = [groups[0], { ...groups[1], archived: true }, groups[2]];
    renderPanel(server({
      'GET /api/v1/inputs/5/annotations': { annotations: [to_annotation(annotation(9)), to_annotation(annotation(12, { group: 2, labels: ['oops'] }))], sets },
      'GET /api/v1/annotation-sets': { sets: [groups[0], groups[2]], can_create: true, own_set_name: 'alice/annotations' },
    }));
    const show = await screen.findByRole('checkbox', { name: 'Show sandbox' });
    expect(show).not.toBeChecked();
    expect(editor.current.viewer.editableRegions.map(r => r.id)).toEqual([9]);
    expect(screen.getByRole('heading', { name: 'Annotations 1' })).toBeInTheDocument();
    fireEvent.click(show);
    expect(editor.current.viewer.editableRegions.map(r => r.id)).toEqual([9, 12]);
    expect(screen.getByRole('heading', { name: 'Annotations 2' })).toBeInTheDocument();
  });

  test('a name that a set they archived has: brought back, and drawn into', async () => {
    const old = group(9, { name: 'noise/old', ...of_alice, archived: true });
    let back = false;
    const { calls } = renderPanel(server({
      'GET /api/v1/annotation-sets': () => [200, { sets: back ? [...groups, { ...old, archived: false }] : groups, can_create: true, own_set_name: 'alice/annotations' }],
      'POST /api/v1/annotation-sets': () => [409, { error: 'You already have a set named noise/old (archived).', reason: 'name_taken', set: old }],
      'PATCH /api/v1/annotation-sets/9': () => { back = true; return [200, { ...old, archived: false }]; },
    }));
    await screen.findByRole('button', { name: /^day/ });
    fireEvent.change(screen.getByRole('combobox', { name: 'Draw into' }), { target: { value: '__new__' } });
    const dialog = await screen.findByRole('dialog', { name: /New set of annotations/ });
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Name' }), { target: { value: 'noise/old' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create set' }));
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Bring it back, with its annotations' }));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0]).toMatchObject({ url: '/api/v1/annotation-sets/9', body: { archived: false, project: 'p' } });
    await waitFor(() => expect(editor.current.draw_group.id).toBe(9));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /New set/ })).toBeNull());
  });

  test("its creator has a set's settings; others who edit its annotations don't (bug: anyone archived it for everybody)", async () => {
    const { calls } = renderPanel(server({
      'PATCH /api/v1/annotation-sets/2': (url, body) => [200, group(2, { name: 'sandbox', ...of_alice, ...body })],
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'Edit the set sandbox' }));
    const dialog = await screen.findByRole('dialog', { name: /Set sandbox/ });
    // personal: nobody else to edit it
    expect(within(dialog).getByRole('radio', { name: 'Everyone who sees it' })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('radio', { name: 'People on this project (p)' }));
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Everyone who sees it' }));
    expect(dialog).toHaveTextContent('The set stays yours: its name, its color and archiving it.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
    expect(sent(calls, 'PATCH')[0]).toMatchObject({ url: '/api/v1/annotation-sets/2', body: { visibility: 'project', editors: 'everyone', project: 'p' } });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByRole('button', { name: 'Edit the set isp/defects' })).toBeNull();
  });

  test('external sources show after QA-Board\'s sets, read-only', async () => {
    stubApi({
      ...server(),
      'GET /api/v1/output/image/annotations/iqe': { groups: [{ id: 'w1', label: 'Workspace 1', mine: true }], annotations: [{ id: 'a', group: 'w1', x: 1, y: 2, w: 3, h: 4, label: 'Noise' }] },
    });
    renderWithProviders(<Harness input={the_input}/>, { user: alice, siteConfig: { annotation_sources: [{ id: 'iqe', label: 'IQE' }] } });
    const source = await screen.findByRole('region', { name: 'Annotations in IQE' });
    expect(await within(source).findByText('Workspace 1')).toBeInTheDocument();
    await waitFor(() => expect(editor.current.viewer.editableRegions.find(r => r.id === 'ext:iqe:a')).toMatchObject({ readOnly: true, label: 'Noise' }));
    fireEvent.click(within(source).getByRole('button', { name: /^Noise/ }));
    expect(screen.getByRole('region', { name: 'Selected annotation' })).toHaveTextContent('IQE');
  });

  test('Esc is the viewer\'s while drawing or with an annotation selected', async () => {
    renderPanel();
    await screen.findByRole('button', { name: /^day/ });
    expect(editor.current.captures_escape).toBe(false);
    act(() => { editor.current.setDrawing(true); });
    expect(editor.current.captures_escape).toBe(true);
  });
});


describe('the Inputs page', () => {
  const inputs = [
    { id: 1, database: '/data', path: 'night/IMG_1.raw', name: 'IMG_1.raw', folder: 'night', runs: 1, annotations: 2 },
    { id: 2, database: '/data', path: 'night/IMG_2.raw', name: 'IMG_2.raw', folder: 'night', runs: 1, annotations: 0 },
  ];
  const renderInputs = url => {
    const calls = stubApi({
      'GET /api/v1/inputs': { inputs, total: 2, databases: [], folders: [], annotation_sets: [{ id: 3, name: 'isp/defects', count: 1 }], labels: [{ label: 'night', count: 1 }] },
      'GET /api/v1/collections': { collections: [] },
    });
    history.replace(url);
    renderWithProviders(
      <HistoryRouter history={history}><RouteMatch match={{ path: route_paths.inputs, url: url.split('?')[0], params: { project_id: 'p' } }}><InputsPage/></RouteMatch></HistoryRouter>,
      { user: alice },
    );
    return calls;
  };
  const query_of = () => Object.fromEntries(new URLSearchParams(window.location.search));

  test('filters by set, label, "with annotations", with counts, in the URL', async () => {
    const calls = renderInputs('/p/inputs');
    const facets = await screen.findByRole('region', { name: 'Annotations' });
    expect(within(facets).getByRole('button', { name: /isp\/defects/ })).toHaveTextContent('1');
    fireEvent.click(within(facets).getByRole('button', { name: /isp\/defects/ }));
    expect(query_of()).toMatchObject({ annotation_set: '3' });
    fireEvent.click(within(facets).getByRole('button', { name: /night/ }));
    fireEvent.click(within(facets).getByRole('button', { name: /With annotations/ }));
    expect(query_of()).toMatchObject({ annotation_set: '3', label: 'night', has_annotations: '1' });
    await waitFor(() => expect(calls.some(c => c.url.includes('annotation_set=3') && c.url.includes('label=night') && c.url.includes('has_annotations=1'))).toBe(true));
    // the tags above the grid remove them
    fireEvent.click(within(screen.getByText('with annotations').closest('.bp6-tag')).getByRole('button'));
    expect(query_of().has_annotations).toBeUndefined();
  });

  test('a count of annotations on the thumbnails', async () => {
    renderInputs('/p/inputs');
    const annotated = await screen.findByRole('gridcell', { name: 'IMG_1.raw, 2 annotations' });
    expect(within(annotated).getByText('2')).toBeInTheDocument();
    expect(screen.getByRole('gridcell', { name: 'IMG_2.raw' })).toBeInTheDocument();
  });

  test('a set made in the viewer is in the filters once it is closed (bug: after a reload)', async () => {
    let drawn = 0;
    const input = { ...inputs[1], image_width: 1000, image_height: 500 };
    const sky = group(8, { name: 'alice/annotations', ...of_alice });
    const calls = stubApi({
      'GET /api/v1/inputs': () => [200, { inputs: [input], total: 1, databases: [], folders: [], annotation_sets: drawn ? [{ id: 8, name: 'alice/annotations', count: 1 }] : [], labels: [] }],
      'GET /api/v1/inputs/2': { ...input, runs: [], same_path: [] },
      'GET /api/v1/inputs/2/annotations': () => [200, { annotations: [], sets: drawn ? [sky] : [], image_width: 1000, image_height: 500 }],
      'POST /api/v1/inputs/2/annotations': (url, body) => [201, to_annotation(annotation(++drawn, { input: 2, labels: [], ...from_body(body), group: 8 }))],
      'GET /api/v1/annotation-sets': () => [200, { sets: drawn ? [sky] : [], can_create: true, own_set_name: 'alice/annotations' }],
      'GET /api/v1/collections': { collections: [] },
    });
    const facets = () => calls.filter(c => c.url.includes('facets=metadata')).length;
    history.replace('/p/inputs?input=night/IMG_2.raw');
    renderWithProviders(<HistoryRouter history={history}><RouteMatch match={{ path: route_paths.inputs, url: '/p/inputs', params: { project_id: 'p' } }}><InputsPage/></RouteMatch></HistoryRouter>, { user: alice });
    fireEvent.click(await screen.findByRole('button', { name: 'Add region' }));
    await waitFor(() => expect(drawn).toBe(1));
    const before = facets();
    fireEvent.click(screen.getByRole('button', { name: 'Close the viewer' }));
    expect(await within(await screen.findByRole('region', { name: 'Annotations' })).findByRole('button', { name: /alice\/annotations/ })).toBeInTheDocument();
    expect(facets()).toBe(before + 1);
  });
});
