// The regions people mark on a sound: what the audio viewer adds to the timeline's (../../timeline/__tests__/).
// Run with: cd webapp && npm test -- --run src/viewers/audio
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { AudioViewer } from '../AudioViewer';
import { encodeWav } from '../wav';

const file = encodeWav([Float32Array.from({ length: 80000 }, (_, i) => 0.5 * Math.sin(i / 3))], 8000);
beforeEach(() => vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, arrayBuffer: async () => file.slice(0) }))));
afterEach(() => vi.unstubAllGlobals());

const RECT = { left: 0, right: 1000, top: 0, bottom: 100, width: 1000, height: 100 };
const regions = [{ id: 1, start: 2, end: 4, label: 'Siren' }, { id: 2, start: 6, end: 7, label: 'Horn' }];
const open = async props => {
  const calls = { onRegionSelect: vi.fn(), onRegionCreate: vi.fn(), onRegionChange: vi.fn() };
  const node = extra => <><AudioViewer src="/sound.wav" {...calls} {...props} {...extra}/><button>Next input</button><input aria-label="Search"/></>;
  const { container, rerender } = render(node());
  await screen.findByText(/8 kHz/);
  // jsdom lays out nothing: 10 s over 1000 pixels
  container.querySelectorAll('.qa-audio-lanes, .qa-audio-lane, .qa-audio-lanes *').forEach(element => { element.getBoundingClientRect = () => RECT; });
  return { ...calls, container, lane: container.querySelector('.qa-audio-lane'), again: extra => rerender(node(extra)) };
};
const drag = (element, from, to) => {
  // the waveform gets the moves itself, the regions' are the window's: they bubble
  fireEvent.pointerDown(element, { button: 0, clientX: from });
  fireEvent.pointerMove(element, { clientX: to });
  fireEvent.pointerUp(element, { clientX: to });
};
const position = () => screen.getByRole('slider', { name: 'Position' });
const key = (name, element = position()) => !fireEvent.keyDown(element, { key: name });

describe('annotations on a sound', () => {
  it('selects a part when it is dragged, that R or a button make a region', async () => {
    const onSelectionChange = vi.fn();
    const { lane, onRegionCreate } = await open({ onSelectionChange });
    drag(lane, 100, 300);
    expect(onSelectionChange).toHaveBeenLastCalledWith({ start: 1, end: 3, loop: true });
    expect(onRegionCreate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Annotate/ }));
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 1, end: 3 });
    expect(onSelectionChange).toHaveBeenLastCalledWith(null);
    drag(lane, 500, 600);
    key('r');
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 5, end: 6 });
  });

  it('draws on the waveform after R', async () => {
    const onDrawingChange = vi.fn(), onSelectionChange = vi.fn();
    const { lane, onRegionCreate, again } = await open({ drawing: false, onDrawingChange, onSelectionChange });
    key('r');
    expect(onDrawingChange).toHaveBeenLastCalledWith(true);
    again({ drawing: true });
    drag(lane, 800, 900);
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 8, end: 9 });
    expect(onSelectionChange).not.toHaveBeenCalled();
  });

  it("leaves the keyboard to the app's field for the region just drawn", async () => {
    const { lane, again } = await open({ drawing: true, onDrawingChange: vi.fn(), editableRegions: [] });
    drag(lane, 800, 900);
    again({ editableRegions: [{ id: 'new-1', start: 8, end: 9 }], selectedRegion: 'new-1', renderSelectedRegion: () => <input aria-label="Its label"/> });
    const input = screen.getByLabelText('Its label');
    input.focus();
    // the browser's click after the drag
    fireEvent.click(lane);
    expect(input).toHaveFocus();
  });

  it('goes to a region, and moves it with the arrows from its bar: from the position, they seek', async () => {
    const { container, again, onRegionChange, onRegionSelect } = await open({ editableRegions: regions, selectedRegion: null });
    key('ArrowRight');
    expect(position()).toHaveAttribute('aria-valuetext', '0:01.000 of 0:10.000');
    key(']');
    expect(onRegionSelect).toHaveBeenLastCalledWith(1);
    expect(position()).toHaveAttribute('aria-valuetext', '0:02.000 of 0:10.000');
    again({ selectedRegion: 1 });
    key('ArrowRight');
    expect(position()).toHaveAttribute('aria-valuetext', '0:03.000 of 0:10.000');
    expect(screen.getByRole('button', { name: /Siren, 0:02–0:04/ })).toBeInTheDocument();
    const bar = container.querySelector('.qa-timeline-selected .qa-timeline-bar');
    // a click on it leaves it the focus, one on the waveform gives it to the position
    fireEvent.click(bar, { detail: 1 });
    expect(bar).toHaveFocus();
    // 10 s over the 600 pixels jsdom's viewer has
    key('ArrowRight', bar);
    expect(position()).toHaveAttribute('aria-valuetext', '0:03.000 of 0:10.000');
    // another key sends it
    key('Shift', bar);
    expect(onRegionChange).not.toHaveBeenCalled();
    key('m', bar);
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 2.02, end: 4.02 }, { reason: 'nudge' });
    fireEvent.click(container.querySelector('.qa-audio-lane'));
    expect(position()).toHaveFocus();
  });

  it('moves the end of a region with Alt, by less when zoomed in, and the window follows', async () => {
    const { container, onRegionChange } = await open({ editableRegions: regions, selectedRegion: 1 });
    const bar = () => container.querySelector('.qa-timeline-selected .qa-timeline-bar');
    // not the browser's Back
    expect(!fireEvent.keyDown(bar(), { key: 'ArrowLeft', altKey: true, shiftKey: true })).toBe(true);
    key('m', bar());
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 2, end: 3.8 }, { reason: 'nudge' });
    // large: the 2.4 s around it, and 4 ms per pixel
    key('z', bar());
    expect(!fireEvent.keyDown(bar(), { key: 'ArrowRight', altKey: true })).toBe(true);
    key('m', bar());
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 2, end: 4.005 }, { reason: 'nudge' });
    // out of the window
    for (let i = 0; i < 6; i++) fireEvent.keyDown(bar(), { key: 'ArrowRight', shiftKey: true });
    expect(screen.getByText(/^0:02\.\d+–0:04\.\d+$/)).toHaveTextContent('0:02.042–0:04.442');
  });

  it("is what the page is about with pageKeys: the arrows seek wherever the focus is, but where they're used", async () => {
    await open({ editableRegions: regions, selectedRegion: null, pageKeys: true });
    const button = screen.getByRole('button', { name: 'Next input' });
    expect([key('ArrowRight', document.body), key('ArrowRight', button), key('ArrowRight', screen.getByRole('button', { name: 'Zoom in' }))]).toEqual([true, true, true]);
    expect(position()).toHaveAttribute('aria-valuetext', '0:03.000 of 0:10.000');
    expect([key(' ', button), key('ArrowRight', screen.getByLabelText('Search'))]).toEqual([false, false]);
    key('ArrowRight', screen.getByRole('slider', { name: 'Volume' }));
    expect(position()).toHaveAttribute('aria-valuetext', '0:03.000 of 0:10.000');
  });

  it("leaves [ and ] to the page's parts until a region is selected", async () => {
    const presets = [{ start: 1, end: 2, label: 'Intro' }, { start: 8, end: 9, label: 'Outro' }];
    const { onRegionSelect, again } = await open({ editableRegions: regions, selectedRegion: null, regions: presets });
    expect(key(']')).toBe(true);
    expect(onRegionSelect).not.toHaveBeenCalled();
    expect(position()).toHaveAttribute('aria-valuetext', '0:01.000 of 0:10.000');
    again({ selectedRegion: 1 });
    key(']');
    expect(onRegionSelect).toHaveBeenLastCalledWith(2);
  });

  it('marks nothing while the sound is decoded', async () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
    const onRegionCreate = vi.fn();
    const { container } = render(<AudioViewer src="/slow.wav" editableRegions={[]} drawing onDrawingChange={vi.fn()} onRegionCreate={onRegionCreate}/>);
    const targets = container.querySelectorAll('.qa-audio-lane, .qa-timeline-lanes');
    expect(targets.length).toBeGreaterThan(0);
    targets.forEach(element => drag(element, 100, 300));
    expect(onRegionCreate).not.toHaveBeenCalled();
  });

  it('says what the keys do to screen readers', async () => {
    const { again } = await open({ editableRegions: regions, selectedRegion: null });
    const status = screen.getAllByRole('status').find(element => element.matches('.qa-timeline-status'));
    expect(status).toBeEmptyDOMElement();
    key(']');
    again({ selectedRegion: 1 });
    expect(status).toHaveTextContent('Siren, 0:02–0:04, 1 of 2');
    again({ selectedRegion: null });
    key('i');
    expect(status).toHaveTextContent('Starts at 0:02');
  });

  it("gets the keys pressed around it, but in fields, and leaves the page's arrows", async () => {
    const { onRegionSelect } = await open({ editableRegions: regions, selectedRegion: null });
    const button = screen.getByRole('button', { name: 'Next input' });
    expect(key(']', button)).toBe(true);
    expect(onRegionSelect).toHaveBeenLastCalledWith(1);
    expect(key('ArrowRight', document.body)).toBe(false);
    expect(key(' ', button)).toBe(false);
    onRegionSelect.mockClear();
    expect(key(']', screen.getByLabelText('Search'))).toBe(false);
    expect(onRegionSelect).not.toHaveBeenCalled();
  });

  it('shows what the app gives next to the region, whose keys are its own', async () => {
    const onRegionDelete = vi.fn();
    await open({ editableRegions: regions, selectedRegion: 1, onRegionDelete, renderSelectedRegion: ({ label }) => <input aria-label="Its label" defaultValue={label}/> });
    const input = screen.getByLabelText('Its label');
    input.focus();
    expect(input).toHaveFocus();
    fireEvent.keyDown(input, { key: 'Delete' });
    expect(onRegionDelete).not.toHaveBeenCalled();
    key('Delete');
    expect(onRegionDelete).toHaveBeenCalledWith(1);
  });

  it('lists its keys, only with annotations', async () => {
    await open();
    key('?');
    expect(screen.getByText(/a new one while it plays/)).toBeInTheDocument();
  });

  it('changes nothing without them', async () => {
    const onSelectionChange = vi.fn();
    const { container, lane } = await open({ onRegionCreate: undefined, onRegionChange: undefined, onRegionSelect: undefined, onSelectionChange });
    expect(container.querySelector('.qa-timeline')).toBe(null);
    drag(lane, 100, 300);
    expect(onSelectionChange).toHaveBeenLastCalledWith({ start: 1, end: 3, loop: true });
    expect(screen.queryByRole('button', { name: /Annotate/ })).not.toBeInTheDocument();
    expect([key('r'), key('i'), key('o')]).toEqual([false, false, false]);
    expect(key('l', document.body)).toBe(false);
    key('?');
    await waitFor(() => expect(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument());
    expect(screen.queryByText(/a new one while it plays/)).not.toBeInTheDocument();
  });
});
