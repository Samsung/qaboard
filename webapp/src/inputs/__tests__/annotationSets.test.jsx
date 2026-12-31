/**
 * The page of the sets of annotations (AnnotationSetsPage.jsx): whose they are, how many annotations; who sees them, their name, archiving
 * them, changed from there; what it says when there are none.
 * Run with: cd webapp && npm test -- annotationSets
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { RouteMatch, history } from '../../routing/router';
import { route_paths } from '../../routing/route_paths';
import { code, renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';
import { toaster } from '../../toaster';
import { inputs_like } from '../api';
import AnnotationSetsPage from '../AnnotationSetsPage';


const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice A' };
const bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
const set = (id, fields = {}) => ({
  id, name: `s${id}`, description: '', visibility: 'everyone', project: null, editors: 'creator', mine: true, can_edit: true, can_share: true,
  created_by: { id: 1, user_name: 'alice', full_name: 'Alice A' }, archived: false, inherited: false, count: 0, inputs: 0, elsewhere: 0, changed_at: null, ...fields,
});
const truth = set(1, { name: 'labels/road-users', description: 'Every car and cyclist', count: 1200, inputs: 300, elsewhere: 40 });
const of_bob = set(2, { name: 'review/missed', mine: false, can_edit: false, can_share: false, created_by: bob, visibility: 'project', project: 'p', count: 2, inputs: 1 });

const answers = (overrides = {}) => ({
  'GET /api/v1/annotation-sets': { sets: [truth, of_bob], can_create: true, own_set_name: 'alice/annotations' },
  'GET /api/v1/annotation-sets/1/labels': { labels: [{ label: 'car', count: 900 }, { label: 'cyclist', count: 300 }] },
  'GET /api/v1/annotation-sets/1?': { ...truth, annotators: [] },
  'PATCH /api/v1/annotation-sets/1': (url, body) => [200, { ...truth, ...body }],
  ...overrides,
});
const renderPage = (served = answers(), user = alice) => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ url, method, body });
    const key = Object.keys(served).sort((a, b) => b.length - a.length).find(k => `${method} ${url}`.startsWith(k));
    const answer = key ? served[key] : {};
    const [status, data] = typeof answer === 'function' ? answer(url, body) : [200, answer];
    return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  }));
  history.replace('/p/annotations');
  renderWithProviders(
    <HistoryRouter history={history}><RouteMatch match={{ path: route_paths.annotations, url: '/p/annotations', params: { project_id: 'p' } }}><AnnotationSetsPage/></RouteMatch></HistoryRouter>,
    { user, siteConfig: {} },
  );
  return calls;
};
const sent = (calls, method) => calls.filter(c => c.method === method);
const last_toast = () => vi.mocked(toaster.show).mock.calls.at(-1)?.[0];

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(toaster.show).mockClear();
});


test("one's own sets first, with their annotations here and elsewhere, and links to the inputs", async () => {
  const calls = renderPage();
  const mine = await screen.findByRole('region', { name: 'Your sets' });
  expect(within(mine).getByRole('link', { name: '1,200 on 300 inputs' })).toHaveAttribute('href', '/p/inputs?annotation_set=1');
  expect(within(mine).getByText('40 in other projects')).toBeInTheDocument();
  const others = screen.getByRole('region', { name: "Others' sets" });
  expect(within(others).getByText('by Bob B')).toBeInTheDocument();
  expect(within(others).getByText('People on p · only Bob B edits it')).toBeInTheDocument();
  // nothing to change in someone else's
  expect(within(others).queryByRole('button', { name: /Archive|Edit/ })).not.toBeInTheDocument();
  expect(calls[0].url).toContain('counts=1');
});

test('a set opens on its labels, that filter the inputs, and how to use it', async () => {
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'labels/road-users' }));
  expect(await screen.findByRole('link', { name: /^car 900/ })).toHaveAttribute('href', '/p/inputs?annotation_set=1&label=car');
  expect(screen.getByText(code(/annotations:\n {4}# to keep those of a day: labels\/road-users@\d{4}-\d\d-\d\d\n {4}sets: labels\/road-users\n.*\n {2}# one_run_per: annotation$/))).toBeInTheDocument();
  expect(screen.getByText(code(/annotations\.find\(\n {4}"labels\/road-users"/))).toBeInTheDocument();
});

test('search looks at names, descriptions and people', async () => {
  renderPage();
  fireEvent.change(await screen.findByRole('searchbox', { name: 'Search sets' }), { target: { value: 'bob' } });
  expect(screen.getByRole('button', { name: 'review/missed' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'labels/road-users' })).not.toBeInTheDocument();
  // links to the page keep it
  await waitFor(() => expect(window.location.search).toBe('?q=bob'));
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search sets' }), { target: { value: 'nothing' } });
  expect(screen.getByText('No set matches')).toBeInTheDocument();
});

test('who sees a set changes from the list', async () => {
  const calls = renderPage();
  fireEvent.click(await screen.findByRole('button', { name: /Everyone · only you edit it/ }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Who sees it: Only me' }));
  await waitFor(() => expect(sent(calls, 'PATCH').map(c => c.body)).toEqual([{ visibility: 'personal', project: 'p' }]));
});

test("people are told first when others won't see their regions anymore", async () => {
  const calls = renderPage(answers({ 'GET /api/v1/annotation-sets/1?': { ...truth, annotators: [{ user: bob, count: 3 }] } }));
  fireEvent.click(await screen.findByRole('button', { name: /Everyone · only you edit it/ }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Who sees it: Only me' }));
  expect(await screen.findByText(/Bob B made 3 annotations in labels\/road-users/)).toBeInTheDocument();
  expect(sent(calls, 'PATCH')).toEqual([]);
  fireEvent.click(screen.getByRole('button', { name: 'Make it only mine' }));
  await waitFor(() => expect(sent(calls, 'PATCH')).toHaveLength(1));
});

test('archiving a set can be undone', async () => {
  const calls = renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Archive labels/road-users' }));
  await waitFor(() => expect(last_toast()?.action?.text).toBe('Undo'));
  last_toast().action.onClick();
  await waitFor(() => expect(sent(calls, 'PATCH').map(c => c.body.archived)).toEqual([true, false]));
});

test("what the server refuses is said, with the set's name", async () => {
  renderPage(answers({ 'PATCH /api/v1/annotation-sets/1': () => [403, { error: 'Only its creator can.' }] }));
  fireEvent.click(await screen.findByRole('button', { name: 'Archive labels/road-users' }));
  await waitFor(() => expect(last_toast()?.message).toBe('labels/road-users: Only its creator can.'));
});

test("a name that a set they don't see has: another one is asked for", async () => {
  const error = "A set that you don't see is already named labels/secret: pick another name.";
  const calls = renderPage(answers({ 'PATCH /api/v1/annotation-sets/1': () => [409, { error, reason: 'name_taken' }] }));
  fireEvent.click(await screen.findByRole('button', { name: 'Edit labels/road-users' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Name/ }), { target: { value: 'labels/secret' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText(error)).toBeInTheDocument();
  expect(sent(calls, 'PATCH')[0].body).toEqual({ name: 'labels/secret', project: 'p' });
  // where they type another, and Esc closes the dialog
  expect(within(dialog).getByRole('textbox', { name: /^Name/ })).toHaveFocus();
});

test('without any set: how to draw some, or to import labels', async () => {
  renderPage(answers({ 'GET /api/v1/annotation-sets': { sets: [], can_create: true } }));
  expect(await screen.findByRole('heading', { name: /No annotations on the inputs of p yet/ })).toBeInTheDocument();
  expect(screen.getByText(code(/^qa annotations import labels\/road-users labels.json .* --project p$/))).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'New set…' }));
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
});

test('a set just made is the one drawn into; so is an empty one, from the list', async () => {
  usePrefsStore.setState({ annotationDrawInto: {} });
  const made = set(9, { name: 'noise/flat', public_id: 'nnnnnnnnnnnnnnnn' });
  let sets = [truth];
  renderPage(answers({
    'GET /api/v1/annotation-sets': () => [200, { sets, can_create: true }],
    'POST /api/v1/annotation-sets': () => { sets = [truth, made]; return [201, made]; },
  }));
  const button = await screen.findByRole('button', { name: 'New set…' });
  button.focus();
  fireEvent.click(button);
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Name/ }), { target: { value: 'noise/flat' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create set' }));
  await waitFor(() => expect(last_toast()?.action?.text).toBe('Pick an input'));
  expect(usePrefsStore.getState().annotationDrawInto.p).toBe('nnnnnnnnnnnnnnnn');
  // the keyboard goes on from where it was
  await waitFor(() => expect(button).toHaveFocus());
  usePrefsStore.setState({ annotationDrawInto: {} });
  const link = await screen.findByRole('link', { name: 'Draw in it' });
  expect(link).toHaveAttribute('href', '/p/inputs');
  fireEvent.click(link);
  expect(usePrefsStore.getState().annotationDrawInto.p).toBe('nnnnnnnnnnnnnnnn');
});

test('sets that are only used elsewhere are folded, but not in a search', async () => {
  renderPage(answers({ 'GET /api/v1/annotation-sets': { sets: [truth, set(3, { name: 'elsewhere/a', elsewhere: 12 }), set(4, { name: 'new/one' })], can_create: true } }));
  const more = await screen.findByRole('button', { name: '1 set with annotations only in other projects' });
  expect(screen.getByRole('button', { name: 'new/one' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'elsewhere/a' })).not.toBeInTheDocument();
  fireEvent.click(more);
  expect(screen.getByRole('button', { name: 'elsewhere/a' })).toBeInTheDocument();
  fireEvent.click(more);
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search sets' }), { target: { value: 'elsewhere' } });
  expect(screen.getByRole('button', { name: 'elsewhere/a' })).toBeInTheDocument();
});

test("an open set is in the address; its batch runs on inputs like the project's, and is copied", async () => {
  const calls = renderPage(answers({
    'GET /api/v1/inputs?': { inputs: [{ id: 5, path: 'night/dual cam/a.raw' }] },
    'GET /api/v1/annotation-sets/1/labels': { labels: Array.from({ length: 45 }, (_, i) => ({ label: `l${i}`, count: 100 - i })) },
  }));
  fireEvent.click(await screen.findByRole('button', { name: 'labels/road-users' }));
  expect(await screen.findByText(code(/inputs: \["night\/dual cam\/\*\.raw"\]/))).toBeInTheDocument();
  expect(window.location.search).toBe('?open=1');
  expect(screen.getByRole('button', { name: 'Copy: in a batch' })).toBeInTheDocument();
  expect(calls.find(c => c.url.includes('/labels')).url).toContain('limit=200');
  fireEvent.click(await screen.findByRole('button', { name: '+15 more' }));
  expect(screen.getByRole('link', { name: /^l44/ })).toBeInTheDocument();
});

test('a double click archives once', async () => {
  const calls = renderPage();
  const archive = await screen.findByRole('button', { name: 'Archive labels/road-users' });
  fireEvent.click(archive);
  fireEvent.click(archive);
  await waitFor(() => expect(last_toast()?.action?.text).toBe('Undo'));
  expect(sent(calls, 'PATCH')).toHaveLength(1);
});

test('signed out: what to do to draw', async () => {
  renderPage(answers({ 'GET /api/v1/annotation-sets': { sets: [of_bob], can_create: false } }), { is_logged: false });
  expect(await screen.findByRole('button', { name: 'Sign in to make sets and draw' })).toBeInTheDocument();
});

test('globs of inputs like one', () => {
  expect(['street/a.jpg', 'a.png', 'x/y/.hidden', 'rec/folder', 'a [1]/b.raw'].map(inputs_like)).toEqual(['street/*.jpg', '"*.png"', 'x/y/*', 'rec/*', '"a [[]1]/*.raw"']);
});
