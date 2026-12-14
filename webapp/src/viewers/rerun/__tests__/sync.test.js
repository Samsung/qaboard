// What the recording viewer computes without the Rerun viewer: times, frames, layouts, and the sync of two viewers,
// with fake viewers. Run with: cd webapp && npm test -- rerun
import { describe, expect, it, vi } from 'vitest';
import {
  CameraSync, TimeSync, eyesOf, sameEye, withEyes, activeTimelineOf, boundsOf, eyeAbove, followerTime, initialTime, rootFrames, showDataFrames,
  timelinesOf, unionOf, viewsMissingFrame, withEye, withMain3D, withTargetFrame,
} from '../sync';

const state = (timelines, current = 'log_time', time = 0n) => ({
  activeStoreId: 'Recording:a:1',
  recordings: [{
    storeId: 'Recording:a:1',
    timelines: Object.entries(timelines).map(([name, [timeType, start, end]]) => ({ name, timeType, timeRange: { start, end } })),
    currentTime: { timeline: current, time },
  }],
  views: [],
});

describe('timelines', () => {
  it('reads the active recording\'s timelines and their ranges', () => {
    const s = state({ log_time: ['timestamp', 100n, 900n], frame: ['sequence', 0n, 41n] });
    expect(timelinesOf(s)).toEqual({
      log_time: { type: 'timestamp', start: 100n, end: 900n },
      frame: { type: 'sequence', start: 0n, end: 41n },
    });
    expect(activeTimelineOf(s)).toBe('log_time');
    expect(timelinesOf(undefined)).toEqual({});
  });
});

describe('followerTime', () => {
  const leader = { log_time: { type: 'timestamp', start: 1_000n, end: 9_000n } };
  const follower = { log_time: { type: 'timestamp', start: 50_000n, end: 58_000n } };
  it('is the same time since the start of each recording', () => {
    expect(followerTime({ time: 3_000, timeline: 'log_time', leader, follower })).toEqual({ timeline: 'log_time', timestampNanos: 52_000n });
  });
  it('or the same timestamp', () => {
    const same = { log_time: { type: 'timestamp', start: 0n, end: 60_000n } };
    expect(followerTime({ time: 3_000, timeline: 'log_time', leader, follower: same, align: 'same' })).toEqual({ timeline: 'log_time', timestampNanos: 3_000n });
  });
  it("isn't before the follower's start, may be past its end", () => {
    const later = { log_time: { type: 'timestamp', start: 5_000n, end: 6_000n } };
    expect(followerTime({ time: 1_000, timeline: 'log_time', leader: later, follower: later, align: 'same' })).toEqual({ timeline: 'log_time', timestampNanos: 5_000n });
    expect(followerTime({ time: 8_000, timeline: 'log_time', leader: later, follower: later, align: 'same' })).toEqual({ timeline: 'log_time', timestampNanos: 8_000n });
  });
  it('uses the unit of the timeline', () => {
    const frames = { frame: { type: 'sequence', start: 0n, end: 10n } };
    const durations = { t: { type: 'duration', start: 0n, end: 10n } };
    expect(followerTime({ time: 4, timeline: 'frame', leader: frames, follower: frames })).toEqual({ timeline: 'frame', sequence: 4n });
    expect(followerTime({ time: 4, timeline: 't', leader: durations, follower: durations })).toEqual({ timeline: 't', durationNanos: 4n });
  });
  it("is undefined when the follower doesn't have the timeline", () => {
    expect(followerTime({ time: 4, timeline: 'frame', leader, follower })).toBeUndefined();
    expect(followerTime({ time: undefined, timeline: 'log_time', leader, follower })).toBeUndefined();
  });
});

describe('initialTime', () => {
  const timelines = { log_time: { type: 'timestamp', start: 1_000_000_000n, end: 41_000_000_000n }, frame: { type: 'sequence', start: 0n, end: 599n } };
  it('is the start, the end, or seconds after the start, paused', () => {
    expect(initialTime(timelines, 'log_time', 'start')).toEqual({ timeline: 'log_time', timestampNanos: 1_000_000_000n, playState: 'paused' });
    expect(initialTime(timelines, 'log_time', 'end')).toEqual({ timeline: 'log_time', timestampNanos: 41_000_000_000n, playState: 'paused' });
    expect(initialTime(timelines, 'log_time', '2.5')).toEqual({ timeline: 'log_time', timestampNanos: 3_500_000_000n, playState: 'paused' });
    expect(initialTime(timelines, 'log_time', 100)).toEqual({ timeline: 'log_time', timestampNanos: 41_000_000_000n, playState: 'paused' });
    expect(initialTime(timelines, 'frame', 12)).toEqual({ timeline: 'frame', sequence: 12n, playState: 'paused' });
  });
  it("is Rerun's default without a time, or with one it doesn't read", () => {
    expect(initialTime(timelines, 'log_time', undefined)).toBeUndefined();
    expect(initialTime(timelines, 'log_time', 'later')).toBeUndefined();
    expect(initialTime(timelines, 'other', 'end')).toBeUndefined();
  });
});

describe('the frames of the data', () => {
  // what getTransformGraph() says of an MCAP with ROS' tf: map -> odom -> base_link -> camera, and the image plane
  const graph = {
    frames: [
      { id: 'map', kind: 'named' }, { id: 'odom', kind: 'named' }, { id: 'base_link', kind: 'named' },
      { id: 'camera', kind: 'named' }, { id: 'camera_image_plane', kind: 'named' },
      { id: 'tf#/', kind: 'entity_path' }, { id: 'tf#/tf', kind: 'entity_path' },
    ],
    edges: [
      { parent: 'odom', child: 'base_link' }, { parent: 'map', child: 'odom' }, { parent: 'base_link', child: 'camera' },
      { parent: 'tf#/', child: 'tf#/tf' },
    ],
  };
  it('has map as root', () => {
    expect(rootFrames(graph)).toEqual(['map']);
  });
  it('prefers map, world, odom..., then the biggest tree', () => {
    const two = { frames: ['earth', 'world', 'a', 'b', 'c', 'd'].map(id => ({ id, kind: 'named' })), edges: [
      { parent: 'earth', child: 'a' }, { parent: 'world', child: 'b' }, { parent: 'c', child: 'd' },
    ] };
    expect(rootFrames(two)).toEqual(['world', 'earth', 'c']);
    expect(rootFrames({ frames: [{ id: 'x', kind: 'named' }], edges: [] })).toEqual([]);
    expect(rootFrames(undefined)).toEqual([]);
  });

  const views = [
    { viewId: 'v1', class: '3D', reports: [{ severity: 'error', summary: 'No transform path from "map" to the view\'s target frame ("tf#/").' }] },
    { viewId: 'v2', class: '3D', reports: [] },
    { viewId: 'v3', class: '2D', reports: [{ severity: 'error', summary: 'No transform path from "x" to the view\'s target frame ("tf#/").' }] },
  ];
  it("finds the 3D views that can't show the data's frames", () => {
    expect(viewsMissingFrame({ views }, {}).map(v => v.viewId)).toEqual(['v1']);
    // a target frame chosen already, e.g. by a blueprint, stays
    const chosen = { '/view/v1/SpatialInformation': { SpatialInformation: { target_frame: 'odom' } } };
    expect(viewsMissingFrame({ views }, chosen)).toEqual([]);
  });
  it('shows them in the root frame, keeping the rest of the blueprint', () => {
    const blueprint = { '/viewport': { ViewportBlueprint: { root_container: 'c' } } };
    expect(withTargetFrame(blueprint, [views[0]], 'map')).toEqual({
      ...blueprint,
      '/view/v1/SpatialInformation': { SpatialInformation: { target_frame: 'map' } },
    });
  });
  it('sets the blueprint of a viewer, or leaves it', async () => {
    const viewer = {
      getState: async () => ({ views }),
      getBlueprint: async () => ({ blueprint: {} }),
      getTransformGraph: async () => ({ graph }),
      setBlueprint: vi.fn(async () => ({})),
    };
    expect(await showDataFrames(viewer)).toBe('map');
    expect(viewer.setBlueprint).toHaveBeenCalledWith({ '/view/v1/SpatialInformation': { SpatialInformation: { target_frame: 'map' } } }, { kind: 'recording' });
    expect(await showDataFrames(viewer, 'odom')).toBe('odom');
    const fine = { ...viewer, getState: async () => ({ views: [views[1]] }), setBlueprint: vi.fn() };
    expect(await showDataFrames(fine)).toBeUndefined();
    expect(fine.setBlueprint).not.toHaveBeenCalled();
  });
});

describe('the camera above', () => {
  it('sees the points without the 1% farthest', () => {
    const points = Array.from({ length: 1000 }, (_, i) => [i / 100, -i / 200, i % 3]);
    points.push([1e6, 1e6, 1e6]);
    const box = boundsOf([points, [[0, 0, 0]]]);
    expect(box.min).toEqual([expect.closeTo(0.1, 1), expect.closeTo(-4.95, 1), 0]);
    expect(box.max[0]).toBeLessThan(10);
    expect(boundsOf([[]])).toBeUndefined();
  });
  it('is above the center, looking down, z up', () => {
    const eye = eyeAbove({ min: [0, 0, 0], max: [10, 4, 2] });
    expect(eye.look_target).toEqual([5, 2, 0]);
    expect(eye.position[0]).toBe(5);
    expect(eye.position[1]).toBeLessThan(2);
    expect(eye.position[2]).toBeGreaterThan(10);
    expect(eye.eye_up).toEqual([0, 0, 1]);
  });
  it('is the same for both recordings: their union', () => {
    expect(unionOf({ min: [0, 0, 0], max: [1, 1, 1] }, { min: [-1, 0, 0], max: [0, 2, 1] })).toEqual({ min: [-1, 0, 0], max: [1, 2, 1] });
    expect(unionOf(undefined, { min: [0, 0, 0], max: [1, 1, 1] })).toEqual({ min: [0, 0, 0], max: [1, 1, 1] });
  });
  it('is set on the 3D views', () => {
    const eye = { kind: 'Orbital', position: [0, 0, 1] };
    expect(withEye({}, [{ viewId: 'v1' }], eye)).toEqual({ '/view/v1/EyeControls3D': { EyeControls3D: eye } });
  });
});

describe('the layout of a card', () => {
  const blueprint = (contents, extra = {}) => ({
    '/viewport': { ViewportBlueprint: { root_container: 'root' } },
    '/container/root': { ContainerBlueprint: { container_kind: 'Grid', contents, visible: true, ...extra } },
  });
  const views = [{ viewId: 'a', class: '3D' }, { viewId: 'b', class: '2D' }, { viewId: 'c', class: 'TimeSeries' }];
  it('gives the 3D view two thirds of the width, next to the other view', () => {
    const patched = withMain3D(blueprint(['/view/b', '/view/a']), { views: views.slice(0, 2) }, 'new');
    expect(patched['/container/root'].ContainerBlueprint).toEqual({
      container_kind: 'Horizontal', contents: ['/view/a', '/view/b'], col_shares: [2, 1], visible: true,
    });
  });
  it('stacks the other views', () => {
    const patched = withMain3D(blueprint(['/view/a', '/view/b', '/view/c']), { views }, 'side');
    expect(patched['/container/root'].ContainerBlueprint.contents).toEqual(['/view/a', '/container/side']);
    expect(patched['/container/side'].ContainerBlueprint).toEqual({ container_kind: 'Vertical', contents: ['/view/b', '/view/c'], visible: true });
  });
  it('leaves layouts without one 3D view, and its own', () => {
    expect(withMain3D(blueprint(['/view/a']), { views: views.slice(0, 1) }, 'x')).toBeUndefined();
    expect(withMain3D(blueprint(['/view/b', '/view/c']), { views: views.slice(1) }, 'x')).toBeUndefined();
    const two3d = [{ viewId: 'a', class: '3D' }, { viewId: 'd', class: '3D' }];
    expect(withMain3D(blueprint(['/view/a', '/view/d']), { views: two3d }, 'x')).toBeUndefined();
    const done = blueprint(['/view/a', '/view/b'], { container_kind: 'Horizontal', col_shares: [2, 1] });
    expect(withMain3D(done, { views: views.slice(0, 2) }, 'x')).toBeUndefined();
    expect(withMain3D({}, { views }, 'x')).toBeUndefined();
  });
});

// A fake Rerun viewer: its time, its events, the calls it gets
const fakeViewer = timelines => {
  const listeners = {};
  const viewer = {
    time: undefined,
    calls: [],
    on: (event, callback) => {
      (listeners[event] ??= []).push(callback);
      return () => { listeners[event] = listeners[event].filter(c => c !== callback); };
    },
    emit: (event, value) => (listeners[event] ?? []).forEach(c => c(value)),
    listeners: event => (listeners[event] ?? []).length,
    getState: async () => state(timelines, 'log_time', viewer.time),
    setTime: vi.fn(async options => { viewer.calls.push(options); }),
  };
  return viewer;
};
const settle = () => new Promise(r => setTimeout(r, 0));

describe('TimeSync', () => {
  const timelines_new = { log_time: ['timestamp', 1_000n, 9_000n] };
  const timelines_ref = { log_time: ['timestamp', 101_000n, 109_000n] };

  it('pauses the follower, and sends it the time of the leader', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_ref);
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    expect(v_ref.calls[0]).toEqual({ playState: 'paused' });
    v_new.emit('time_update', { time: 3_000 });
    await settle();
    expect(v_ref.calls.at(-1)).toEqual({ timeline: 'log_time', timestampNanos: 103_000n, playState: 'paused' });
    // the follower's own updates are ours: ignored
    const sent = v_new.setTime.mock.calls.length;
    v_ref.emit('time_update', { time: 103_000 });
    await settle();
    expect(v_new.setTime.mock.calls.length).toBe(sent);
  });

  it('follows the viewer people use', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_ref);
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    sync.setLeader('reference');
    v_ref.emit('time_update', { time: 108_000 });
    await settle();
    expect(v_new.calls.at(-1)).toEqual({ timeline: 'log_time', timestampNanos: 8_000n, playState: 'paused' });
  });

  it('sends only the latest time while a call is pending', async () => {
    const sync = new TimeSync({ align: 'same' });
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_new);
    let release;
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    v_ref.setTime.mockClear();
    v_ref.setTime.mockImplementationOnce(() => new Promise(r => { release = r; }));
    v_new.emit('time_update', { time: 2_000 });
    v_new.emit('time_update', { time: 3_000 });
    v_new.emit('time_update', { time: 4_000 });
    await settle();
    expect(v_ref.setTime).toHaveBeenCalledTimes(1);
    release();
    await settle();
    await settle();
    expect(v_ref.setTime.mock.calls.map(([o]) => o.timestampNanos)).toEqual([2_000n, 4_000n]);
  });

  it('does nothing when not synced, and stops listening when disposed', async () => {
    const sync = new TimeSync({ enabled: false });
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_ref);
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    v_new.emit('time_update', { time: 3_000 });
    await settle();
    expect(v_ref.setTime).not.toHaveBeenCalled();
    sync.dispose();
    expect(v_new.listeners('time_update')).toBe(0);
  });
});

describe('CameraSync', () => {
  const view = id => ({ viewId: id, class: '3D' });
  // a viewer whose blueprint has its 3D view's camera; setBlueprint replaces it
  const fakeViewer = (id, eye) => {
    const viewer = {
      blueprint: { '/viewport': {}, [`/view/${id}`]: {}, ...(eye ? { [`/view/${id}/EyeControls3D`]: { EyeControls3D: eye } } : {}) },
      sets: 0,
      getState: async () => ({ views: [view(id), { viewId: 'cam', class: '2D' }] }),
      getBlueprint: async () => ({ blueprint: viewer.blueprint }),
      setBlueprint: async blueprint => { viewer.sets += 1; viewer.blueprint = blueprint; },
    };
    return viewer;
  };
  const eyeOf = (viewer, id) => viewer.blueprint[`/view/${id}/EyeControls3D`]?.EyeControls3D;
  // a clock the loop moves forward when it sleeps
  const clock = () => {
    let t = 0;
    return { now: () => t, sleep: async ms => { t += ms; } };
  };

  it('reads and writes the cameras of 3D views, in order', () => {
    const eye = { position: [1, 2, 3], look_target: [0, 0, 0] };
    const blueprint = { '/view/a/EyeControls3D': { EyeControls3D: eye } };
    expect(eyesOf(blueprint, [view('a'), view('b')])).toEqual([eye, undefined]);
    const other = { '/view/x/EyeControls3D': { EyeControls3D: { kind: 'Orbital', position: [9, 9, 9] } }, '/viewport': {} };
    const patched = withEyes(other, [view('x')], [eye]);
    expect(patched['/view/x/EyeControls3D'].EyeControls3D).toEqual({ kind: 'Orbital', position: [1, 2, 3], look_target: [0, 0, 0] });
    expect(patched['/viewport']).toBe(other['/viewport']);
    // nothing to change
    expect(withEyes(patched, [view('x')], [eye])).toBeUndefined();
    expect(withEyes(other, [view('x')], [undefined])).toBeUndefined();
  });

  it('takes 32-bit floats for the same camera', () => {
    expect(sameEye({ position: [0.1, 2] }, { position: [Math.fround(0.1), 2] })).toBe(true);
    expect(sameEye({ position: [0.1, 2] }, { position: [0.2, 2] })).toBe(false);
    expect(sameEye({ kind: 'Orbital' }, { kind: 'FirstPerson' })).toBe(false);
  });

  it("gives the other viewer the camera of the one people move, until they're done", async () => {
    const { now, sleep } = clock();
    const sync = new CameraSync({ now, sleep, interval: 50, tail: 200 });
    const a = fakeViewer('a', { position: [1, 1, 1], look_target: [0, 0, 0] });
    const b = fakeViewer('b');
    sync.attach('new', a);
    sync.attach('reference', b);
    await sync.touch('new');
    await sync.sending.reference;
    expect(eyeOf(b, 'b')).toEqual({ position: [1, 1, 1], look_target: [0, 0, 0] });
    // its other views are kept
    expect(b.blueprint['/view/b']).toEqual({});
    // the same camera isn't sent again
    const sets = b.sets;
    await sync.touch('new');
    expect(b.sets).toBe(sets);
  });

  it('follows the viewer people use, and reads while the pointer is down', async () => {
    const { now, sleep } = clock();
    const sync = new CameraSync({ now, sleep, interval: 50, tail: 100 });
    const a = fakeViewer('a', { position: [1, 1, 1] });
    const b = fakeViewer('b', { position: [5, 5, 5] });
    sync.attach('new', a);
    sync.attach('reference', b);
    // a drag in the reference: its camera moves while the loop runs
    let reads = 0;
    const getBlueprint = b.getBlueprint;
    b.getBlueprint = async () => {
      reads += 1;
      if (reads === 3) b.blueprint = { ...b.blueprint, '/view/b/EyeControls3D': { EyeControls3D: { position: [6, 6, 6] } } };
      if (reads === 6) sync.release();
      return getBlueprint();
    };
    await sync.touch('reference', { down: true });
    await sync.sending.new;
    expect(reads).toBeGreaterThanOrEqual(6);
    expect(eyeOf(a, 'a')).toEqual({ position: [6, 6, 6] });
  });

  it('does nothing when not synced, with one viewer, or once disposed', async () => {
    const { now, sleep } = clock();
    const a = fakeViewer('a', { position: [1, 1, 1] });
    const b = fakeViewer('b');
    const off = new CameraSync({ now, sleep, enabled: false });
    off.attach('new', a);
    off.attach('reference', b);
    await off.touch('new');
    const alone = new CameraSync({ now, sleep });
    alone.attach('new', a);
    await alone.touch('new');
    const disposed = new CameraSync({ now, sleep });
    disposed.attach('new', a);
    disposed.attach('reference', b);
    disposed.dispose();
    await disposed.touch('new');
    expect(b.sets).toBe(0);
  });

  it('sends only the latest cameras while a call is pending', async () => {
    const sync = new CameraSync();
    const b = fakeViewer('b');
    let release;
    const setBlueprint = b.setBlueprint;
    b.setBlueprint = vi.fn(async blueprint => {
      await new Promise(r => { release = r; });
      return setBlueprint(blueprint);
    });
    sync.attach('reference', b);
    const sending = sync.send('reference', [{ position: [1, 0, 0] }]);
    await vi.waitFor(() => expect(b.setBlueprint).toHaveBeenCalledTimes(1));
    sync.send('reference', [{ position: [2, 0, 0] }]);
    sync.send('reference', [{ position: [3, 0, 0] }]);
    release();
    await vi.waitFor(() => expect(b.setBlueprint).toHaveBeenCalledTimes(2));
    release();
    await sending;
    expect(eyeOf(b, 'b')).toEqual({ position: [3, 0, 0] });
  });
});
