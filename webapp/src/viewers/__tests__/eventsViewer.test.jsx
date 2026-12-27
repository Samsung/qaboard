/**
 * The list of a run's events on its card: found without configuration, against the reference's, and the moment people pick
 * Run with: cd webapp && npx vitest run src/viewers/__tests__/eventsViewer
 */
import { fireEvent, screen, waitFor } from '@testing-library/react';

import { OutputCard } from '../OutputCard';
import { renderWithProviders } from '../../test-utils';

// The Rerun viewer needs WebGL: we only check where the card sends it
const { seek } = vi.hoisted(() => ({ seek: vi.fn() }));
vi.mock('../rerun/RecordingViewer', async () => {
  const { useImperativeHandle } = await import('react');
  return { RecordingViewer: ({ ref, src }) => {
    useImperativeHandle(ref, () => ({ seek: (...at) => seek(src, ...at) }), [src]);
    return <div>{src}</div>;
  } };
});

const jsonl = (...events) => events.map(event => JSON.stringify(event)).join('\n');
const collision = { time: 121.7, name: 'collision', severity: 'error', text: 'with pallet_3' };
const slip = time => ({ time, name: 'wheel_odometry', severity: 'warning', text: 'slip' });
const picked = time => ({ time, name: 'picked', text: 'pallet_7' });
const after = jsonl(collision, picked(42), slip(10), slip(20), { time: 118.3, name: 'planner', severity: 'error', count: 14, duration: 3.2 });
const before = jsonl(picked(41), slip(11), { time: 88.7, name: 'lidar', severity: 'error', text: 'timeout' });
const labels = { new: 'fix', reference: 'main', colors: { new: { css: 'blue' }, reference: { css: 'purple' } } };

let files;
const requested = () => fetch.mock.calls.map(([url]) => new URL(String(url?.url ?? url), 'http://localhost').pathname);
beforeEach(() => {
  files = {};
  seek.mockClear();
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = new URL(String(url?.url ?? url), 'http://localhost').pathname;
    return path in files ? new Response(files[path]) : new Response('not found', { status: 404 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const run = (id, contents, data = {}) => {
  files[`/s/${id}/manifest.outputs.json`] = JSON.stringify(Object.fromEntries(Object.keys(contents).map(path => [path, { md5: `${id}${path}`, st_size: 1 }])));
  for (const [path, content] of Object.entries(contents)) files[`/s/${id}/${path}`] = content;
  return { id, output_dir_url: `/s/${id}`, data, test_input_path: 'mission', configurations: [], extra_parameters: {}, metrics: {} };
};
const card = (output_new, output_ref, { controls = { show: {} }, config = {}, onControlsChange = () => {} } = {}) => renderWithProviders(
  <OutputCard project="p" config={config} output_new={output_new} output_ref={output_ref} labels={labels} viewable controls={controls} onControlsChange={onControlsChange}/>,
);
// the rows' texts: "02:01.7 collision with pallet_3 new"
const rows = () => [...document.querySelectorAll('[data-row]')].map(row => [...row.querySelectorAll('span')]
  .filter(span => span.className.match(/qa-events-(time|name|text|facts|was|change)\b/)).map(span => span.textContent).filter(Boolean).join(' '));

test('shows what is new and gone, by time, for runs of `qa run` too, and folds the rest', async () => {
  card(run(1, { 'events.jsonl': after }), run(2, { 'events.jsonl': before }));
  expect(await screen.findByRole('heading', { name: 'Events' })).toBeInTheDocument();
  expect(await screen.findByText('2 new events')).toBeInTheDocument();
  expect(rows()).toEqual(['01:28.7 lidar timeout gone', '01:58.3 planner ×14 · 3.2 s new', '02:01.7 collision with pallet_3 new']);
  fireEvent.click(screen.getByRole('button', { name: '1 in both' }));
  // it happened a second later than in the reference
  expect(rows().at(-1)).toBe('00:42.0 picked pallet_7 was at 00:41.0');
  // warnings: counted, and shown when people ask
  fireEvent.click(screen.getByRole('checkbox', { name: 'Warnings (2, 1 new)' }));
  expect(rows()).toContain('00:20.0 wheel_odometry slip new');
  // severity is said, not only colored
  expect(screen.getAllByRole('button', { name: /Error.*collision/ })).toHaveLength(1);
});

test("an error that isn't the reference's shows what it was, and those in both are counted", async () => {
  const error = (time, text, name = 'collision') => ({ time, name, severity: 'error', text });
  const reference = run(2, { 'events.jsonl': jsonl(error(10, 'with pallet_3'), error(20, 'no vacuum on cup 3', 'gripper')) });
  const { unmount } = card(run(1, { 'events.jsonl': jsonl(error(300, 'with a person'), error(60, 'no vacuum on cup 4', 'gripper')) }), reference);
  expect((await screen.findByText('Nothing new')).parentElement).toHaveTextContent('Nothing new, 1 changed vs main, 1 error in both');
  expect(rows()).toEqual(['05:00.0 collision with a person was at 00:10.0: with pallet_3 changed']);
  fireEvent.click(screen.getByRole('button', { name: '1 in both' }));
  expect(rows().at(-1)).toBe('01:00.0 gripper no vacuum on cup 4 was at 00:20.0');
  unmount();
  // without a text now, and more than three share a row
  card(run(3, { 'events.jsonl': jsonl(...[1, 2, 3, 4].map(time => error(time))) }), run(4, { 'events.jsonl': jsonl(...[1, 2, 3, 4].map(time => error(time, `with pallet_${time}`))) }));
  expect((await screen.findByText('Nothing new')).parentElement).toHaveTextContent('Nothing new, 4 changed vs main');
  expect(rows()).toEqual(['00:01.0 collision ×4 · until 00:04.0 was: with pallet_1 changed']);
});

test('without a reference, or when it has no events file, nothing is said to be new', async () => {
  const { unmount } = card(run(1, { 'events.jsonl': after }));
  expect(await screen.findByText('3 events')).toBeInTheDocument();
  expect(rows()).toEqual(['00:42.0 picked pallet_7', '01:58.3 planner ×14 · 3.2 s', '02:01.7 collision with pallet_3']);
  unmount();
  card(run(3, { 'events.jsonl': after }), run(4, { 'other.txt': '' }));
  expect(await screen.findByText(/nothing to compare with in/)).toHaveTextContent('nothing to compare with in main');
  expect(screen.queryByText('new')).not.toBeInTheDocument();
});

test('a reference without any event was measured: what happens now is new', async () => {
  card(run(1, { 'events.jsonl': after }), run(2, { 'events.jsonl': '' }));
  expect(await screen.findByText('3 new events')).toBeInTheDocument();
});

test('no events on both sides', async () => {
  card(run(1, { 'events.jsonl': '' }), run(2, { 'events.jsonl': '' }));
  expect((await screen.findByText('No events')).parentElement).toHaveTextContent('No events, like main');
});

test('clicking an event keeps its moment in the controls, clicking it again forgets it', async () => {
  const onControlsChange = vi.fn();
  const [output, reference] = [run(1, { 'events.jsonl': after }), run(2, { 'events.jsonl': before })];
  const { unmount } = card(output, reference, { onControlsChange });
  fireEvent.click(await screen.findByRole('button', { name: /collision/ }));
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment: { run: 1, time: 121.7 } });
  unmount();
  card(output, reference, { onControlsChange, controls: { show: {}, moment: { run: 1, time: 121.7 } } });
  const marked = await screen.findByRole('button', { name: /collision/, pressed: true });
  expect(screen.getAllByRole('button', { pressed: true })).toHaveLength(1);
  fireEvent.click(marked);
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment: undefined });
});

test('the recording goes to the event clicked, again when people click it again', async () => {
  const onControlsChange = vi.fn();
  const sdk = { sdk: {} };
  const [output, reference] = [run(1, { 'drive.mcap': '', 'drive.events.jsonl': after }, sdk), run(2, { 'drive.mcap': '', 'drive.events.jsonl': before }, sdk)];
  const { unmount } = card(output, reference, { onControlsChange });
  await screen.findByText('/s/1/drive.mcap');
  fireEvent.click(await screen.findByRole('button', { name: /collision/ }));
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment: { run: 1, time: 121.7 } });
  // gone: its time is the reference's
  fireEvent.click(screen.getByRole('button', { name: /lidar/ }));
  const moment = { run: 1, time: 88.7, side: 'reference' };
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment });
  expect(seek).not.toHaveBeenCalled();
  unmount();
  // a link
  card(output, reference, { onControlsChange, controls: { show: {}, moment } });
  await screen.findByText('/s/1/drive.mcap');
  await waitFor(() => expect(seek.mock.calls).toEqual([['/s/1/drive.mcap', 88.7, 'reference']]));
  onControlsChange.mockClear();
  fireEvent.click(await screen.findByRole('button', { name: /lidar/, pressed: true }));
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment });
});

test('with several recordings, the one of the event goes there', async () => {
  const onControlsChange = vi.fn();
  const output = run(1, { 'a.mcap': '', 'b.mcap': '', 'b.events.jsonl': after }, { sdk: {} });
  const { unmount } = card(output, undefined, { onControlsChange });
  fireEvent.click(await screen.findByRole('button', { name: /collision/ }));
  const moment = { run: 1, time: 121.7, recording: 'b' };
  expect(onControlsChange).toHaveBeenLastCalledWith({ moment });
  unmount();
  card(output, undefined, { onControlsChange, controls: { show: {}, moment } });
  await screen.findByText('/s/1/a.mcap');
  await waitFor(() => expect(seek.mock.calls).toEqual([['/s/1/b.mcap', 121.7, undefined]]));
  expect(screen.getByRole('button', { name: /collision/, pressed: true })).toBeInTheDocument();
});

test('of the events at the same time, marks the one clicked, else the most serious', async () => {
  const at = (severity, text) => ({ time: 219.8, name: 'bt_navigator', severity, text });
  const output = run(1, { 'events.jsonl': jsonl(at('warning', 'aborting'), at('error', 'goal failed'), at('info', 'idle')) });
  const props = moment => ({ onControlsChange: () => {}, controls: { show: {}, moment } });
  card(output, undefined, props({ run: 1, time: 219.8 }));
  expect(await screen.findByRole('button', { name: /goal failed/, pressed: true })).toBeInTheDocument();
  // the warnings stay hidden
  expect(rows()).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: /idle/ }));
  expect(screen.getAllByRole('button', { pressed: true })).toEqual([screen.getByRole('button', { name: /idle/ })]);
});

test("a link to an event shows it wherever it is, on its run's card only", async () => {
  const [output, reference] = [run(1, { 'events.jsonl': after }), run(2, { 'events.jsonl': before })];
  const { unmount } = card(output, reference, { controls: { show: {}, moment: { run: 1, time: 10 } } });
  // a warning, that both have
  expect(await screen.findByRole('button', { name: /wheel_odometry/, pressed: true })).toBeInTheDocument();
  unmount();
  card(output, reference, { controls: { show: {}, moment: { run: 9, time: 121.7 } } });
  expect(await screen.findByText('2 new events')).toBeInTheDocument();
  expect(screen.queryByRole('button', { pressed: true })).not.toBeInTheDocument();
});

test('arrows move between the events, one Tab stop for all', async () => {
  card(run(1, { 'events.jsonl': after }), run(2, { 'events.jsonl': before }));
  await screen.findByText('2 new events');
  const [first, second, last] = document.querySelectorAll('[data-row]');
  expect([first, second, last].map(row => row.tabIndex)).toEqual([0, -1, -1]);
  first.focus();
  fireEvent.keyDown(first, { key: 'ArrowDown' });
  expect(second).toHaveFocus();
  fireEvent.keyDown(second, { key: 'End' });
  expect(last).toHaveFocus();
});

test("files of that name that aren't events: not shown without being asked, as text when a project lists them", async () => {
  const other = jsonl({ type: 'click', at: '2026-12-01' });
  const { unmount } = card(run(1, { 'events.jsonl': other }));
  // the card says it has nothing to show
  expect(await screen.findByText(/Nothing to show/)).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Events' })).not.toBeInTheDocument();
  unmount();
  card(run(1, { 'events.jsonl': other }), undefined, { config: { outputs: { visualizations: [{ name: 'Clicks', path: 'events.jsonl' }] } } });
  expect(await screen.findByText(/Not a file of events/)).toBeInTheDocument();
});

test('several files, and hidden in the View options: not asked for', async () => {
  const output = run(1, { 'a.events.jsonl': after, 'b.events.jsonl': before });
  card(output, undefined, { controls: { show: { 'Events: b.events.jsonl': false } } });
  expect(await screen.findByRole('heading', { name: 'Events: a.events.jsonl' })).toBeInTheDocument();
  await waitFor(() => expect(requested()).toContain('/s/1/a.events.jsonl'));
  expect(requested()).not.toContain('/s/1/b.events.jsonl');
});

test("in qaboard.yaml, with a type, instead of the card's own", async () => {
  card(run(1, { 'log/faults.jsonl': after, 'events.jsonl': before }), undefined, { config: { outputs: { visualizations: [{ name: 'Faults', path: 'log/faults.jsonl', type: 'events' }] } } });
  expect(await screen.findByText('3 events')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Events' })).not.toBeInTheDocument();
});
