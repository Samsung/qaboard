// The track and its keys, with a player that only seeks. Run with: cd webapp && npm test -- --run src/viewers/timeline
import { useRef, useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';

import { moveInterval } from '../intervals';
import { RegionCard, Timeline } from '../Timeline';
import { useIntervalDrag } from '../useIntervalDrag';
import { useTimeRegions } from '../useTimeRegions';

// 10 s over 1000 pixels: a pixel is 10 ms
const RECT = { left: 0, right: 1000, top: 0, bottom: 24, width: 1000, height: 24 };
const player = { seek: vi.fn(), play: vi.fn(), playOnce: vi.fn(), setLoop: vi.fn(), show: vi.fn(), focus: vi.fn() };
let playing = false;

const ALL = { start: 0, end: 10 };
const Track = ({ shown = ALL, onPan, time: initial_time = 5, duration = 10, loading, unavailable, ...props }) => {
  const [time, setTime] = useState(initial_time);
  const [guide, setGuide] = useState(null);
  const root = useRef(null);
  const [element, setElement] = useState(null);
  const what = useTimeRegions(props, {
    ...player, duration, no_times: unavailable, time: () => time, isPlaying: () => playing,
    seek: t => { player.seek(t); setTime(t); },
    nudge: (region, key, { shift }) => {
      const by = { ArrowLeft: -1, ArrowRight: 1 }[key] * (shift ? 0.1 : 0.01);
      if (!by) return null;
      const { start, end } = moveInterval(region, by, { duration: 10 });
      return { start, end };
    },
  });
  const [drag, startDrag] = useIntervalDrag(what, { element, shown, duration, time, onPan }, what.press);
  const card = what.selected && !drag && props.renderSelectedRegion?.(what.selected);
  // oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- the viewer's keys
  return <div ref={root} data-testid="viewer" onKeyDown={event => { if (what.onKey(event)) event.preventDefault(); }}>
    <div ref={setElement} data-testid="axis">
      <Timeline what={what} drag={drag} startDrag={startDrag} shown={shown} width={1000} time={time} guide={guide} onGuide={setGuide} ruler onSeek={setTime} empty="Drag here" loading={loading} unavailable={unavailable}/>
    </div>
    <output aria-label="message">{what.message}</output>
    <output aria-label="status">{what.status}</output>
    {card && <RegionCard root={root} find={() => null}>{card}</RegionCard>}
  </div>;
};
const callbacks = () => ({
  onRegionSelect: vi.fn(), onRegionCreate: vi.fn(), onRegionChange: vi.fn(), onRegionDelete: vi.fn(), onRegionDuplicate: vi.fn(),
  onRegionToggle: vi.fn(), onRegionEdit: vi.fn(), onRegionHover: vi.fn(), onDrawingChange: vi.fn(),
});
const regions = [
  { id: 1, start: 1, end: 3, label: 'Siren' },
  { id: 2, start: 3, end: 4, label: 'Horn' },
  { id: 3, start: 6, end: 8, label: 'Theirs', readOnly: true },
];
const track = props => {
  const calls = callbacks();
  const result = render(<Track editableRegions={regions} {...calls} {...props}/>);
  screen.getByTestId('axis').getBoundingClientRect = () => RECT;
  return { ...calls, ...result, again: next => result.rerender(<Track editableRegions={regions} {...calls} {...props} {...next}/>) };
};
const bar = name => screen.getByRole('button', { name });
const drag = (element, from, to, { release = true, ...options } = {}) => {
  fireEvent.pointerDown(element, { button: 0, clientX: from, clientY: 5, ...options });
  if (to !== from) fireEvent.pointerMove(window, { clientX: to, clientY: 5, ...options });
  if (release) fireEvent.pointerUp(window, { clientX: to, clientY: 5, ...options });
};
const click = (element, at, options) => drag(element, at, at, options);
const lanes = () => document.querySelector('.qa-timeline-lanes');
const handle = end => document.querySelector(`.qa-timeline-handle-${end}`);
// whether the viewer used it
const key = (name, options) => !fireEvent.keyDown(screen.getByTestId('viewer'), { key: name, ...options });

beforeEach(() => {
  playing = false;
  Object.values(player).forEach(mock => mock.mockClear());
});

describe('the track', () => {
  it('names its bars, for screen readers too', () => {
    track({ selectedRegion: 1 });
    expect(bar('Siren, 0:01–0:03 · 2 s')).toHaveAttribute('aria-pressed', 'true');
    expect(bar('Theirs, 0:06–0:08 · 2 s, read-only')).toHaveAttribute('aria-pressed', 'false');
    expect(document.querySelectorAll('.qa-timeline-bar[tabindex="0"]')).toHaveLength(1);
  });

  it('selects with a click, and goes to its start', () => {
    const { onRegionSelect } = track();
    click(bar(/Horn/), 350);
    expect(onRegionSelect).toHaveBeenLastCalledWith(2);
    expect(player.seek).toHaveBeenLastCalledWith(3);
  });

  it('never moves what was not selected', () => {
    const { onRegionChange, onRegionSelect, onRegionCreate } = track();
    drag(bar(/Horn/), 350, 550);
    expect(onRegionSelect).toHaveBeenCalledWith(2);
    expect(onRegionChange).not.toHaveBeenCalled();
    expect(onRegionCreate).not.toHaveBeenCalled();
  });

  it('moves and trims the one selected', () => {
    const { onRegionChange } = track({ selectedRegion: 1 });
    drag(bar(/Siren/), 200, 250);
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 1.5, end: 3.5 }, { reason: 'move' });
    // from where the handle was grabbed: its end doesn't jump
    drag(handle('end'), 305, 355);
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 1, end: 3.5 }, { reason: 'resize' });
    // the others have no handles
    expect(document.querySelectorAll('.qa-timeline-handle')).toHaveLength(2);
  });

  it('snaps within 8 pixels, not with Ctrl', () => {
    const { onRegionChange } = track({ selectedRegion: 1 });
    // the playhead, at 5 s
    drag(handle('end'), 300, 494);
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 1, end: 5 }, { reason: 'resize' });
    drag(handle('end'), 300, 494, { ctrlKey: true });
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 1, end: 4.94 }, { reason: 'resize' });
  });

  it("doesn't snap to regions people can't edit, nor when Ctrl is held before the drag", () => {
    const { onRegionChange, onRegionCreate } = track({ selectedRegion: 1, time: 9 });
    // the other's read-only one starts at 6 s
    drag(handle('end'), 300, 595);
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 1, end: 5.95 }, { reason: 'resize' });
    drag(lanes(), 850, 896);
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 8.5, end: 9 });
    drag(lanes(), 850, 896, { ctrlKey: true });
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 8.5, end: 8.96 });
  });

  it('moves the end two share with Shift', () => {
    const { onRegionChange } = track({ selectedRegion: 1 });
    drag(handle('end'), 300, 350, { shiftKey: true });
    expect(onRegionChange.mock.calls).toEqual([[1, { start: 1, end: 3.5 }, { reason: 'resize' }], [2, { start: 3.5, end: 4 }, { reason: 'resize' }]]);
  });

  it('draws in the empty part, and over the others while drawing', () => {
    const { onRegionCreate, again } = track();
    drag(lanes(), 900, 850);
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 8.5, end: 9 });
    expect(player.seek).toHaveBeenLastCalledWith(8.5);
    again({ drawing: true });
    drag(bar(/Siren/), 150, 220);
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 1.5, end: 2.2 });
  });

  it('says what is drawn, with the next label, and Escape cancels it', () => {
    const { onRegionCreate, onRegionSelect } = track({ drawing: true, drawingLabel: { text: 'Wind', color: '#080' } });
    drag(lanes(), 850, 950, { release: false });
    expect(document.querySelector('.qa-timeline-badge')).toHaveTextContent('Wind · 0:08.5–0:09.5 · 1 s');
    fireEvent.keyDown(document.body, { key: 'Escape' });
    fireEvent.pointerUp(window, { clientX: 950, clientY: 5 });
    expect(onRegionCreate).not.toHaveBeenCalled();
    expect(onRegionSelect).not.toHaveBeenCalled();
  });

  it('makes one with two clicks while drawing', () => {
    const { onRegionCreate } = track({ drawing: true });
    click(lanes(), 850);
    expect(onRegionCreate).not.toHaveBeenCalled();
    click(lanes(), 920);
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 8.5, end: 9.2 });
  });

  it('copies with Alt, ticks with Shift, plays with a double click', () => {
    const { onRegionDuplicate, onRegionToggle, onRegionSelect } = track();
    drag(bar(/Horn/), 350, 550, { altKey: true });
    expect(onRegionDuplicate).toHaveBeenCalledWith(2, { start: 5, end: 6 });
    click(bar(/Horn/), 350, { shiftKey: true });
    expect(onRegionToggle).toHaveBeenCalledWith(2);
    expect(onRegionSelect).not.toHaveBeenCalled();
    fireEvent.doubleClick(bar(/Siren/));
    expect(player.playOnce).toHaveBeenCalledWith(regions[0]);
  });

  it('scrolls near its ends when it is zoomed', () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] });
    const onPan = vi.fn();
    track({ shown: { start: 0, end: 4 }, onPan });
    drag(lanes(), 900, 999, { release: false });
    act(() => vi.advanceTimersByTime(200));
    expect(onPan.mock.calls.length).toBeGreaterThan(2);
    expect(onPan.mock.calls.every(([by]) => by > 0)).toBe(true);
    fireEvent.pointerUp(window, { clientX: 999, clientY: 5 });
    onPan.mockClear();
    act(() => vi.advanceTimersByTime(200));
    expect(onPan).not.toHaveBeenCalled();
  });

  it('follows the finger that started, not another one', () => {
    const { onRegionChange, onRegionCreate } = track({ selectedRegion: 1 });
    const first = { pointerId: 1, isPrimary: true }, second = { pointerId: 2, isPrimary: false };
    drag(bar(/Siren/), 200, 250, { ...first, release: false });
    drag(lanes(), 900, 950, second);
    fireEvent.pointerMove(window, { clientX: 700, clientY: 5, ...second });
    fireEvent.pointerCancel(window, second);
    expect([onRegionChange.mock.calls, onRegionCreate.mock.calls]).toEqual([[], []]);
    fireEvent.pointerUp(window, { clientX: 250, clientY: 5, ...first });
    expect(onRegionChange.mock.calls).toEqual([[1, { start: 1.5, end: 3.5 }, { reason: 'move' }]]);
    expect(onRegionCreate).not.toHaveBeenCalled();
  });

  it('marks nothing until the file says how long it is', () => {
    const { onRegionCreate, onRegionChange, again } = track({ editableRegions: [], duration: 0, loading: true, drawing: true });
    const tryAll = () => {
      drag(lanes(), 100, 300);
      click(lanes(), 100);
      click(lanes(), 300);
      return [key('r'), key('i'), key('o')];
    };
    expect(tryAll()).toEqual([false, false, false]);
    // it never will: it says so
    again({ loading: false, unavailable: "Times can't be marked" });
    expect(tryAll()).toEqual([true, true, true]);
    expect(screen.getByLabelText('message')).toHaveTextContent("Times can't be marked");
    expect(screen.queryByText('Drag here')).not.toBeInTheDocument();
    expect([onRegionCreate.mock.calls, onRegionChange.mock.calls]).toEqual([[], []]);
  });

  it('shares what is pointed at', () => {
    const { onRegionHover, again } = track();
    fireEvent.pointerEnter(bar(/Horn/).parentElement);
    expect(onRegionHover).toHaveBeenLastCalledWith(2);
    again({ hoveredRegion: 1 });
    expect(bar(/Siren/).parentElement).toHaveClass('qa-timeline-hovered');
  });

  it('only shows and selects without callbacks to change them', () => {
    const onRegionSelect = vi.fn();
    render(<Track editableRegions={regions} selectedRegion={1} onRegionSelect={onRegionSelect}/>);
    screen.getByTestId('axis').getBoundingClientRect = () => RECT;
    expect(document.querySelector('.qa-timeline-handle')).toBe(null);
    drag(bar(/Siren/), 200, 250);
    ['r', 'i', 'o', 'Delete', '1', 'Enter', 'ArrowLeft'].forEach(name => expect([name, key(name)]).toEqual([name, false]));
    expect(key('d', { ctrlKey: true })).toBe(false);
    key(']');
    expect(onRegionSelect).toHaveBeenLastCalledWith(2);
  });
});

describe('the keys', () => {
  it('mark regions while it plays, and say so: the app then asks for no label', () => {
    playing = true;
    const { onRegionCreate } = track({ time: 1 });
    key('i');
    expect(screen.getByLabelText('message')).toHaveTextContent('Starts at 0:01');
    // it goes on
    fireEvent.pointerDown(document.querySelector('.qa-timeline-ruler'), { button: 0, clientX: 0 });
    key('Escape');
    expect(onRegionCreate).not.toHaveBeenCalled();
    key('i');
    key(']');
    key('o');
    expect(onRegionCreate).toHaveBeenCalledTimes(1);
    expect(onRegionCreate.mock.calls[0][0]).toMatchObject({ by: 'keys' });
  });

  it('start another one from the end of the region selected, or trim it', () => {
    const { onRegionChange, onRegionSelect, onRegionCreate, again } = track({ selectedRegion: 1, time: 3 });
    key('i');
    expect(onRegionChange).not.toHaveBeenCalled();
    expect(onRegionSelect).toHaveBeenLastCalledWith(null);
    expect(onRegionCreate).not.toHaveBeenCalled();
    key('Escape');
    // before it: another one too
    again({ selectedRegion: 3, editableRegions: regions.map(region => ({ ...region, readOnly: false })) });
    key('i');
    key('Escape');
    expect(onRegionChange).not.toHaveBeenCalled();
    // inside: its start
    again({ selectedRegion: 1 });
    key('I', { shiftKey: true });
    key('i');
    expect(onRegionChange).not.toHaveBeenCalled();
    expect(screen.getByLabelText('message')).toHaveTextContent('It starts here already');
    // a click in it goes there
    click(bar(/Siren/), 200);
    key('i');
    expect(onRegionChange).toHaveBeenLastCalledWith(1, { start: 2, end: 3 }, { reason: 'resize' });
  });

  it('never change the region selected while it plays: I starts another one', () => {
    playing = true;
    const { onRegionChange, onRegionSelect } = track({ selectedRegion: 1, time: 2 });
    key('i');
    expect(onRegionChange).not.toHaveBeenCalled();
    expect(onRegionSelect).toHaveBeenLastCalledWith(null);
    expect(screen.getByLabelText('message')).toHaveTextContent('Starts at 0:02');
  });

  it('tell the app that a start is marked, until the key that ends it is over', () => {
    vi.useFakeTimers();
    const onMarkingChange = vi.fn();
    const { unmount } = track({ time: 2, onMarkingChange });
    expect(onMarkingChange).not.toHaveBeenCalled();
    key('i');
    expect(onMarkingChange.mock.calls).toEqual([[true]]);
    key('Escape');
    expect(onMarkingChange).toHaveBeenCalledTimes(1);
    act(() => vi.runOnlyPendingTimers());
    expect(onMarkingChange.mock.calls).toEqual([[true], [false]]);
    key('i');
    unmount();
    vi.runAllTimers();
    expect(onMarkingChange).toHaveBeenLastCalledWith(false);
  });

  it('say which region [ and ] select, and the focus follows from bar to bar', () => {
    const { again } = track({ selectedRegion: 1 });
    bar(/Siren/).focus();
    key(']');
    again({ selectedRegion: 2 });
    expect(screen.getByLabelText('status')).toHaveTextContent('Horn, 0:03–0:04, 2 of 3');
    expect(bar(/Horn/)).toHaveFocus();
  });

  it('nudge, sent once people stop', () => {
    vi.useFakeTimers();
    const { onRegionChange } = track({ selectedRegion: 1 });
    key('ArrowRight');
    key('ArrowRight');
    key('ArrowRight', { shiftKey: true });
    expect(bar(/Siren, 0:01.12–0:03.12/)).toBeInTheDocument();
    expect(onRegionChange).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(700));
    expect(onRegionChange.mock.calls).toEqual([[1, { start: 1.12, end: 3.12 }, { reason: 'nudge' }]]);
  });

  it('nudge a region just made, whose id changes once it is saved', () => {
    vi.useFakeTimers();
    try {
      const made = { start: 1, end: 3, label: 'Siren' };
      const { onRegionChange, again } = track({ editableRegions: [{ id: 'new-1', ...made }], selectedRegion: 'new-1' });
      key('ArrowRight');
      again({ editableRegions: [{ id: 7, ...made }], selectedRegion: 7 });
      expect(bar(/Siren, 0:01.01–0:03.01/)).toBeInTheDocument();
      // from there, not from where it was saved
      key('ArrowRight');
      expect(bar(/Siren, 0:01.02–0:03.02/)).toBeInTheDocument();
      expect(onRegionChange).not.toHaveBeenCalled();
      act(() => { vi.advanceTimersByTime(2000); });
      expect(onRegionChange.mock.calls).toEqual([[7, { start: 1.02, end: 3.02 }, { reason: 'nudge' }]]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('play, loop, copy, delete, edit', () => {
    const props = { onRegionCopy: vi.fn(), onRegionPaste: vi.fn(() => true), onUndo: vi.fn(), onRedo: vi.fn(), onRegionLabelKey: vi.fn(() => true) };
    const { onRegionDuplicate, onRegionDelete, onRegionEdit } = track({ selectedRegion: 1, ...props });
    key(' ', { shiftKey: true });
    expect(player.playOnce).toHaveBeenCalledWith(regions[0]);
    key('l');
    expect(player.setLoop).toHaveBeenLastCalledWith({ start: 1, end: 3 });
    key('l');
    expect(player.setLoop).toHaveBeenLastCalledWith(null);
    key('O', { shiftKey: true });
    expect(player.seek).toHaveBeenLastCalledWith(3);
    key('d', { ctrlKey: true });
    expect(onRegionDuplicate).toHaveBeenCalledWith(1, { start: 3, end: 5 });
    key('c', { metaKey: true });
    expect(props.onRegionCopy).toHaveBeenCalledWith(1);
    key('v', { ctrlKey: true });
    expect(props.onRegionPaste).toHaveBeenCalledTimes(1);
    expect(props.onRegionPaste).toHaveBeenLastCalledWith({ time: expect.any(Number) });
    key('z', { ctrlKey: true });
    key('Z', { ctrlKey: true, shiftKey: true });
    expect([props.onUndo, props.onRedo].map(mock => mock.mock.calls.length)).toEqual([1, 1]);
    key('4');
    expect(props.onRegionLabelKey).toHaveBeenCalledWith(4);
    key('Enter');
    expect(onRegionEdit).toHaveBeenCalledWith(1);
    key('Delete');
    expect(onRegionDelete).toHaveBeenCalledWith(1);
    // the app's
    expect([key('V', { ctrlKey: true, shiftKey: true }), key('j'), key('PageDown')]).toEqual([false, false, false]);
  });
});

it("keeps the app's field when the region it is for gets its id", () => {
  const renderSelectedRegion = region => <input aria-label="Label" data-region={region.id}/>;
  const made = { start: 8.5, end: 9 };
  const { again, onRegionDelete } = track({ editableRegions: [...regions, { id: 'new-1', ...made }], selectedRegion: 'new-1', renderSelectedRegion });
  const input = screen.getByLabelText('Label');
  input.focus();
  fireEvent.change(input, { target: { value: 'sir' } });
  again({ editableRegions: [...regions, { id: 57, ...made }], selectedRegion: 57 });
  expect(screen.getByLabelText('Label')).toBe(input);
  expect(input).toHaveFocus();
  expect(input).toHaveValue('sir');
  expect(input).toHaveAttribute('data-region', '57');
  // what's typed isn't for the viewer
  fireEvent.keyDown(input, { key: 'Delete' });
  expect(onRegionDelete).not.toHaveBeenCalled();
});

it('goes to a region each time the app asks', () => {
  const { again } = track({ focusRegion: { id: 2 } });
  expect(player.focus.mock.calls).toEqual([[regions[1]]]);
  again({ focusRegion: { id: 2 } });
  expect(player.focus).toHaveBeenCalledTimes(2);
});

it('gives the app what it needs for the times people type', () => {
  const onMedia = vi.fn();
  const { again } = track({ onMedia });
  expect(onMedia).toHaveBeenCalledTimes(1);
  const { duration, snap, frameAt } = onMedia.mock.calls[0][0];
  expect([duration, snap(3.2), snap(12), snap(-1), frameAt(3)]).toEqual([10, 3.2, 10, 0, null]);
  again({ onMedia, selectedRegion: 1 });
  expect(onMedia).toHaveBeenCalledTimes(1);
});
