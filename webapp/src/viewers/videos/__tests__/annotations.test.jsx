// The regions people mark on a video. Run with: cd webapp && npm test -- --run src/viewers/videos
import { act, fireEvent, render, screen } from '@testing-library/react';

import { endOfFrames, framesIn } from '../annotations';
import { SyncedPlayback } from '../syncedPlayback';
import { VideoCompare } from '../VideoCompare';
import { FakeVideo } from './fakeVideo';

// 10 s at 25 fps. jsdom doesn't implement media playback, nor layout: the video's pixels are the page's
const load = (video, { duration = 10, width = 400, height = 200 } = {}) => {
  let paused = true, time = 0;
  Object.defineProperties(video, {
    readyState: { value: 4, configurable: true },
    duration: { value: duration, configurable: true },
    videoWidth: { value: width, configurable: true },
    videoHeight: { value: height, configurable: true },
    seeking: { value: false, configurable: true },
    paused: { get: () => paused, configurable: true },
    currentTime: { get: () => time, set: t => { time = t; act(() => { video.dispatchEvent(new Event('seeked')); }); }, configurable: true },
    play: { value: vi.fn(() => { paused = false; return Promise.resolve(); }), configurable: true },
    pause: { value: vi.fn(() => { paused = true; }), configurable: true },
  });
  act(() => { video.dispatchEvent(new Event('loadedmetadata')); });
};
const info = { frames: 250, fps: 25, times: Array.from({ length: 250 }, (_, i) => i / 25) };
const regions = [
  { id: 1, x: 10, y: 20, w: 100, h: 50, start: 1, end: 2, label: 'Car' },
  { id: 2, start: 4, end: 6, label: 'Shaky' },
  { id: 3, x: 200, y: 20, w: 50, h: 50, label: 'Logo' },
];
const open = async (props, { reference, media } = {}) => {
  const calls = { onRegionSelect: vi.fn(), onRegionCreate: vi.fn(), onRegionChange: vi.fn(), onRegionDuplicate: vi.fn() };
  const node = extra => <VideoCompare video={{ url: '/a.mp4', info }} reference={reference && { url: '/b.mp4', info }} {...calls} {...props} {...extra}/>;
  const { container, rerender } = render(node());
  container.querySelectorAll('video').forEach(video => load(video, media));
  await act(async () => {});
  return { ...calls, container, again: extra => rerender(node(extra)) };
};
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(400);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(200);
});
afterEach(() => vi.restoreAllMocks());
const stage = () => document.querySelector('.video-stage');
const key = (name, options) => !fireEvent.keyDown(stage(), { key: name, ...options });
const boxes = () => [...document.querySelectorAll('.qiv-outline-label')].map(label => label.textContent);
const whole = () => [...document.querySelectorAll('.video-whole-regions > span')].map(label => label.textContent);

describe('annotations on a video', () => {
  it('shows the regions of this time over the picture, and all on the track', async () => {
    await open({ editableRegions: regions });
    expect(screen.getByRole('button', { name: 'Car, 0:01–0:02 · 1 s · 25 frames' })).toBeInTheDocument();
    expect([boxes(), whole()]).toEqual([['Logo'], []]);
    // it goes to its start
    key(']');
    expect(boxes().sort()).toEqual(['Car', 'Logo']);
  });

  it('shows the one selected out of its time, with when it is', async () => {
    const { container, again } = await open({ editableRegions: regions, selectedRegion: 1 });
    expect(boxes().sort()).toEqual(['Car · at 0:01–0:02', 'Logo']);
    expect(container.querySelector('.video-regions-away')).not.toBe(null);
    key('I', { shiftKey: true });
    expect(boxes().sort()).toEqual(['Car', 'Logo']);
    expect(container.querySelector('.video-regions-away')).toBe(null);
    again({ selectedRegion: 2 });
    key('I', { shiftKey: true });
    expect([boxes(), whole()]).toEqual([['Logo'], ['Shaky']]);
  });

  it('draws a box on the frame shown, until O says where it ends', async () => {
    const { container, onRegionCreate, onRegionChange, again } = await open({ editableRegions: [], drawing: true });
    const video = container.querySelector('video');
    key(' ');
    key('.');
    const editor = container.querySelector('.qiv-editor');
    fireEvent.pointerDown(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 10, clientY: 20 });
    fireEvent.pointerMove(editor, { pointerId: 1, pointerType: 'mouse', clientX: 110, clientY: 70 });
    fireEvent.pointerUp(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 110, clientY: 70 });
    expect(video.paused).toBe(true);
    const made = { x: 10, y: 20, w: 100, h: 50, start: 0.04, end: 0.08 };
    expect(onRegionCreate).toHaveBeenLastCalledWith({ ...made, imageWidth: 400, imageHeight: 200 });
    again({ editableRegions: [{ id: 5, ...made }], selectedRegion: 5 });
    key('.');
    key('.');
    key('o');
    expect(onRegionChange).toHaveBeenLastCalledWith(5, { start: 0.04, end: 0.16 }, { reason: 'resize' });
  });

  it('marks the frames shown with I and O, the last one included', async () => {
    const { onRegionCreate } = await open({ editableRegions: [] });
    key('.');
    key('i');
    key('.');
    key('.');
    key('o');
    expect(onRegionCreate).toHaveBeenLastCalledWith({ start: 0.04, end: 0.16, by: 'keys' });
  });

  it('moves a box with the arrows, the frames with , and .', async () => {
    const { onRegionChange } = await open({ editableRegions: regions, selectedRegion: 1 });
    key('I', { shiftKey: true });
    key('ArrowRight');
    key('ArrowDown', { shiftKey: true });
    key('.');
    expect(onRegionChange.mock.calls).toEqual([[1, { x: 11, y: 30, w: 100, h: 50 }, { reason: 'nudge' }]]);
  });

  it('changes the size of a box with Alt and the arrows, the end of what has none', async () => {
    const { onRegionChange, again } = await open({ editableRegions: regions, selectedRegion: 3 });
    expect([key('ArrowLeft', { altKey: true }), key('ArrowDown', { altKey: true, shiftKey: true })]).toEqual([true, true]);
    key('.');
    expect(onRegionChange).toHaveBeenLastCalledWith(3, { x: 200, y: 20, w: 49, h: 60 }, { reason: 'nudge' });
    again({ selectedRegion: 2 });
    key('ArrowLeft', { altKey: true });
    key('.');
    expect(onRegionChange).toHaveBeenLastCalledWith(2, { start: 4, end: 5.96 }, { reason: 'nudge' });
  });

  it("goes to the time of a box before it's changed", async () => {
    const { container, onRegionChange, onRegionCreate, again } = await open({ editableRegions: regions, selectedRegion: 1 });
    const handles = () => container.querySelectorAll('.qiv-edit-parts').length;
    expect(handles()).toBe(0);
    expect(key('ArrowRight')).toBe(true);
    expect(container.querySelector('video').currentTime).toBeCloseTo(1, 1);
    expect(boxes()).toContain('Car');
    expect(handles()).toBe(1);
    key(',');
    expect(onRegionChange).not.toHaveBeenCalled();
    // away again: by its label
    expect(handles()).toBe(0);
    const label = [...document.querySelectorAll('.qiv-outline-label')].find(element => /Car/.test(element.textContent));
    fireEvent.pointerDown(label, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 20, clientY: 12 });
    fireEvent.pointerUp(label, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 20, clientY: 12 });
    expect(boxes()).toContain('Car');
    // or on it
    key(',');
    fireEvent.pointerDown(stage(), { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 50, clientY: 40 });
    fireEvent.pointerUp(stage(), { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 50, clientY: 40 });
    expect(boxes()).toContain('Car');
    // also while drawing, where the editor has the pointer
    again({ drawing: true });
    key(',');
    expect(boxes()).not.toContain('Car');
    const editor = container.querySelector('.qiv-editor');
    fireEvent.pointerDown(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 50, clientY: 40 });
    fireEvent.pointerUp(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 50, clientY: 40 });
    expect(boxes()).toContain('Car');
    expect(onRegionCreate).not.toHaveBeenCalled();
  });

  it('gives the app its frames, for the times people type, and says what the keys mark', async () => {
    const onMedia = vi.fn(), onMarkingChange = vi.fn();
    await open({ editableRegions: [], onMedia, onMarkingChange });
    const { duration, snap, frameAt } = onMedia.mock.lastCall[0];
    expect([duration, snap(1.03), snap(99), frameAt(1.05)]).toEqual([10, 1.04, 10, 26]);
    key('.');
    key('i');
    expect(onMarkingChange).toHaveBeenLastCalledWith(true);
    expect(document.querySelector('.qa-timeline-status[role="status"]')).toHaveTextContent('Starts at 0:00.04');
  });

  it('is what the page is about with pageKeys: the arrows step wherever the focus is', async () => {
    const { container, again } = await open({ editableRegions: regions });
    const press = () => !fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    expect(press()).toBe(false);
    again({ pageKeys: true });
    expect(press()).toBe(true);
    expect(container.querySelector('video').currentTime).toBeCloseTo(0.06);
  });

  it('has its last frame when it goes to the end', async () => {
    await open({ editableRegions: [{ id: 1, start: 9, end: 10, label: 'End' }] });
    expect(screen.getByRole('button', { name: 'End, 0:09–0:10 · 1 s · 25 frames' })).toBeInTheDocument();
    const controller = new SyncedPlayback();
    controller.attach(new FakeVideo());
    // estimated from their rate, also a slow one
    for (const fps of [25, 2]) {
      controller.setFps(fps);
      expect(framesIn({ start: 9, end: 10 }, controller)).toEqual({ start: 9 * fps, end: 10 * fps - 1 });
    }
    controller.setFrameTimes(controller.leader, info.times);
    expect(framesIn({ start: 9, end: 10 }, controller)).toEqual({ start: 225, end: 249 });
    expect(framesIn({ start: 1, end: 2 }, controller)).toEqual({ start: 25, end: 49 });
  });

  const drawBox = () => {
    const editor = document.querySelector('.qiv-editor');
    fireEvent.pointerDown(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 10, clientY: 20 });
    fireEvent.pointerMove(editor, { pointerId: 1, pointerType: 'mouse', clientX: 110, clientY: 70 });
    fireEvent.pointerUp(editor, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 110, clientY: 70 });
  };
  it("ends with its last frame when the file doesn't say how long it is", async () => {
    expect(endOfFrames(info.times)).toBeCloseTo(10);
    const onMedia = vi.fn();
    const { onRegionCreate } = await open({ editableRegions: [], drawing: true, onMedia }, { media: { duration: Infinity } });
    expect(onMedia.mock.lastCall[0].duration).toBeCloseTo(10);
    drawBox();
    expect(onRegionCreate).toHaveBeenLastCalledWith(expect.objectContaining({ x: 10, start: 0, end: 0.04 }));
  });

  it("says that times can't be marked when we know neither", async () => {
    const { onRegionCreate } = await open({ video: { url: '/a.webm' }, editableRegions: [], drawing: true }, { media: { duration: Infinity } });
    expect(screen.getAllByText(/times can't be marked/).length).toBeGreaterThan(0);
    key('i');
    key('o');
    drawBox();
    expect(onRegionCreate).not.toHaveBeenCalled();
  });

  it('leaves [ and ] to the regions of a set until one is selected', async () => {
    const regionSets = [{ id: 'presets', label: 'Crops', regions: [{ label: 'A', x: 0, y: 0, w: 50, h: 50 }, { label: 'B', x: 60, y: 0, w: 50, h: 50 }] }];
    const { onRegionSelect, again } = await open({ editableRegions: regions, selectedRegion: null, regionSets });
    expect(key(']')).toBe(true);
    expect(onRegionSelect).not.toHaveBeenCalled();
    again({ selectedRegion: 1 });
    key(']');
    expect(onRegionSelect).toHaveBeenCalledTimes(1);
  });

  it('copies in time what has one, else next to it', async () => {
    const { onRegionDuplicate, again } = await open({ editableRegions: regions, selectedRegion: 1 });
    key('d', { ctrlKey: true });
    expect(onRegionDuplicate).toHaveBeenLastCalledWith(1, { start: 2, end: 3 });
    again({ selectedRegion: 3 });
    key('d', { ctrlKey: true });
    expect(onRegionDuplicate).toHaveBeenLastCalledWith(3, expect.objectContaining({ x: 210, y: 30, w: 50, h: 50 }));
  });

  it("gives the app its own region, not with the label that says when it is", async () => {
    await open({ editableRegions: regions, selectedRegion: 1, renderSelectedRegion: region => <input aria-label="Label" defaultValue={region.label}/> });
    expect(screen.getByLabelText('Label')).toHaveValue('Car');
  });

  it('works while comparing, over the new video', async () => {
    const { container } = await open({ editableRegions: regions }, { reference: true });
    expect(container.querySelectorAll('.qa-timeline')).toHaveLength(1);
    expect(container.querySelectorAll('.qiv-editor')).toHaveLength(1);
  });

  it('changes nothing without them', async () => {
    const { container } = await open({ onRegionCreate: undefined, onRegionChange: undefined, onRegionDuplicate: undefined, onRegionSelect: undefined });
    expect(container.querySelector('.qa-timeline')).toBe(null);
    expect(container.querySelector('.qiv-editor')).toBe(null);
    expect([key('r'), key('o'), key('d', { ctrlKey: true })]).toEqual([false, false, false]);
  });
});
