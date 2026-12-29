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

  it('goes to a region, and moves it with the arrows, that seek without one', async () => {
    const { again, onRegionChange, onRegionSelect } = await open({ editableRegions: regions, selectedRegion: null });
    key('ArrowRight');
    expect(position()).toHaveAttribute('aria-valuetext', '0:01.000 of 0:10.000');
    key(']');
    expect(onRegionSelect).toHaveBeenLastCalledWith(1);
    expect(position()).toHaveAttribute('aria-valuetext', '0:02.000 of 0:10.000');
    again({ selectedRegion: 1 });
    key('ArrowRight');
    expect(position()).toHaveAttribute('aria-valuetext', '0:02.000 of 0:10.000');
    // another key sends it
    key('Shift');
    expect(onRegionChange).not.toHaveBeenCalled();
    key('+');
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 2.01, end: 4.01 }, { reason: 'nudge' });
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
    expect(screen.getByText(/of the region selected, or of a new one/)).toBeInTheDocument();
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
    expect(screen.queryByText(/of the region selected, or of a new one/)).not.toBeInTheDocument();
  });
});
