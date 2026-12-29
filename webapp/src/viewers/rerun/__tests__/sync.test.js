// What the recording viewer computes without the Rerun viewer: times, frames, layouts, and the sync of two viewers,
// with fake viewers. Run with: cd webapp && npm test -- rerun
import { describe, expect, it, vi } from 'vitest';
import {
  CameraSync, TimeSync, eyesOf, sameEye, withEyes, activeTimelineOf, aspectOf, boundsOf, canAlignTimestamps, eyeSeeing, followerTime, initialTime,
  rootFrames, sceneBounds, secondsAfterStart, showDataFrames, timelinesOf, transformBetween, unionOf, viewsMissingFrame, withEye, withMain3D,
  withTargetFrame,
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

describe('seconds after the start', () => {
  const timelines = { log_time: { type: 'timestamp', start: 1_000_000_000n, end: 3_000_000_000n }, frame: { type: 'sequence', start: 0n, end: 599n } };
  it('is on the log time, whatever the active timeline', () => {
    expect(secondsAfterStart(timelines, 'frame', 1.5)).toEqual({ timeline: 'log_time', timestampNanos: 2_500_000_000n, playState: 'paused' });
    const mcap = { ...timelines, message_log_time: { type: 'timestamp', start: 0n, end: 1n } };
    expect(secondsAfterStart(mcap, 'log_time', 0.25)).toEqual({ timeline: 'message_log_time', timestampNanos: 250_000_000n, playState: 'paused' });
  });
  it("isn't limited to the end: the rest may be loading", () => {
    expect(secondsAfterStart(timelines, 'log_time', 60).timestampNanos).toBe(61_000_000_000n);
    expect(secondsAfterStart(timelines, 'log_time', -5).timestampNanos).toBe(1_000_000_000n);
  });
  it("is undefined when we don't know where the recording starts", () => {
    expect(secondsAfterStart({}, undefined, 3)).toBeUndefined();
    expect(secondsAfterStart({ frame: timelines.frame }, 'frame', 3)).toBeUndefined();
    expect(secondsAfterStart(timelines, 'log_time', NaN)).toBeUndefined();
  });
});

describe('"the same timestamps"', () => {
  const at = (start, end) => ({ log_time: { type: 'timestamp', start, end } });
  it('is a choice when recordings overlap, and start at different times', () => {
    expect(canAlignTimestamps(at(0n, 100n), at(10n, 90n), 'log_time')).toBe(true);
    // the same either way
    expect(canAlignTimestamps(at(0n, 100n), at(0n, 90n), 'log_time')).toBe(false);
    // two days
    expect(canAlignTimestamps(at(0n, 100n), at(500n, 600n), 'log_time')).toBe(false);
    expect(canAlignTimestamps(at(0n, 100n), undefined, 'log_time')).toBe(false);
  });
});

describe('the first camera', () => {
  it('sees the points without the strays', () => {
    const points = Array.from({ length: 1000 }, (_, i) => [i / 100, -i / 200, i % 3]);
    points.push([1e6, 1e6, 1e6]);
    const box = boundsOf([points, [[0, 0, 0]]]);
    expect(box.min).toEqual([expect.closeTo(0, 1), expect.closeTo(-4.99, 1), 0]);
    expect(box.max[0]).toBeGreaterThanOrEqual(9.99);
    expect(box.max[0]).toBeLessThan(14);
    expect(boundsOf([[]])).toBeUndefined();
  });

  // where a point is in the view: 1 is its edge
  const seen = ({ position, look_target, eye_up }, aspect, point) => {
    const minus = (a, b) => a.map((x, i) => x - b[i]);
    const dot = (a, b) => a.reduce((sum, x, i) => sum + x * b[i], 0);
    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const unit = a => a.map(x => x / Math.hypot(...a));
    const forward = unit(minus(look_target, position)), right = unit(cross(forward, eye_up)), up = cross(right, forward);
    const p = minus(point, position), depth = dot(p, forward) * Math.tan(27.5 * Math.PI / 180);
    return Math.max(Math.abs(dot(p, right)) / (depth * aspect), Math.abs(dot(p, up)) / depth);
  };
  const box = { min: [-3, 2, 0], max: [37, 14, 3] };
  const corners = Array.from({ length: 8 }, (_, i) => [0, 1, 2].map(a => (i >> a & 1 ? box.max[a] : box.min[a])));
  it.each([['wide', 3], ['square', 1], ['tall', 0.4]])('shows the whole scene, and fills the view: %s', (_, aspect) => {
    for (const camera of ['above', undefined]) {
      const eye = eyeSeeing(box, { aspect, camera });
      const farthest = Math.max(...corners.map(corner => seen(eye, aspect, corner)));
      expect(farthest).toBeLessThan(1);
      expect(farthest).toBeGreaterThan(0.85);
    }
  });
  it('is above the center, z up', () => {
    const eye = eyeSeeing({ min: [0, 0, 0], max: [10, 4, 2] }, { camera: 'above' });
    expect(eye.look_target).toEqual([5, 2, 1]);
    expect(eye.position[0]).toBeCloseTo(5);
    expect(eye.position[1]).toBeLessThan(2);
    expect(eye.position[2]).toBeGreaterThan(8);
    expect(eye.eye_up).toEqual([0, 0, 1]);
  });

  // map -> odom (10 m along x) -> robot (turned by 90 degrees)
  const graph = {
    frames: ['map', 'odom', 'robot', 'camera'].map(id => ({ id, kind: 'named' })),
    edges: [
      { parent: 'map', child: 'odom', source: { kind: 'transform', parent_from_child: [[1, 0, 0, 10], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]] } },
      { parent: 'odom', child: 'robot', source: { kind: 'transform', parent_from_child: [[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]] } },
      { parent: 'robot', child: 'camera', source: { kind: 'pinhole' } },
    ],
  };
  const at = (m, p) => m.map(row => row[0] * p[0] + row[1] * p[1] + row[2] * p[2] + row[3]);
  it('follows the transforms between frames', () => {
    expect(at(transformBetween(graph, 'robot', 'map'), [1, 0, 0])).toEqual([10, 1, 0]);
    expect(at(transformBetween(graph, 'map', 'robot'), [10, 1, 0]).map(x => x + 0)).toEqual([1, 0, 0]);
    // Rerun's entities, without a transform of their own
    const entities = { edges: [{ parent: 'tf#/', child: 'tf#/map', source: { kind: 'implicit_hierarchy' } }] };
    expect(at(transformBetween(entities, 'tf#/map', 'tf#/'), [1, 2, 3])).toEqual([1, 2, 3]);
    expect(transformBetween(graph, 'camera', 'map')).toBeUndefined();
    expect(transformBetween(graph, 'other', 'map')).toBeUndefined();
  });

  const viewerOf = (entities, { end = {} } = {}) => ({
    getState: async () => ({ ...state({ log_time: ['timestamp', 0n, 10n] }), views: [{ viewId: 'v', class: '3D', origin: '/' }] }),
    getRecordingSchema: async () => ({ entities: Object.entries(entities).map(([entityPath, c]) => ({ entityPath, components: Object.keys(c).map(component => ({ component })) })) }),
    getTransformGraph: async () => ({ graph }),
    getBlueprint: async () => ({ blueprint: {} }),
    viewContext: () => ({ latestAt: async (path, names, time) => ({ components: Object.fromEntries(Object.entries(time ? end[path] ?? {} : entities[path]).filter(([name]) => names.includes(name))) }) }),
  });
  it('sees what the 3D view shows: in its frame, at the time cursor and at the end', async () => {
    const viewer = viewerOf({
      '/map': { 'Points3D:positions': [[0, 0, 0]], 'CoordinateFrame:frame': ['map'] },
      '/scan': { 'Points3D:positions': [[5, 0, 0]], 'CoordinateFrame:frame': ['robot'] },
      '/path': { 'LineStrips3D:strips': [[[0, 0, 0], [0, 0, 2]]], 'CoordinateFrame:frame': ['map'] },
      '/hidden': { 'Points3D:positions': [[500, 500, 500]], 'CoordinateFrame:frame': ['camera'] },
      '/image': { 'Image:buffer': [] },
    }, { end: { '/map': { 'Points3D:positions': [[-4, 0, 0]] } } });
    expect(await sceneBounds(viewer)).toEqual({ min: [-4, 0, 0], max: [10, 5, 2] });
  });
  it("is Rerun's own when the data has no points or lines", async () => {
    expect(await sceneBounds(viewerOf({ '/image': { 'Image:buffer': [] } }))).toBeUndefined();
  });
  it("reads the view's shape in a screenshot", async () => {
    const png = new Uint8Array(40);
    new DataView(png.buffer).setUint32(16, 256);
    new DataView(png.buffer).setUint32(20, 128);
    const viewer = { getState: async () => ({ views: [{ viewId: 'v', class: '3D' }] }), takeScreenshot: async () => png };
    expect(await aspectOf(viewer)).toBe(2);
  });

  it("supposes the view's shape when Rerun never answers with a screenshot, and doesn't ask again", async () => {
    vi.useFakeTimers();
    try {
      const takeScreenshot = vi.fn(() => new Promise(() => {}));
      const views = [{ viewId: 'v', class: '3D' }, { viewId: 'w', class: '2D' }];
      const viewer = { getState: async () => ({ views }), takeScreenshot, canvas: { clientWidth: 900, clientHeight: 370 } };
      const aspect = aspectOf(viewer);
      await vi.advanceTimersByTimeAsync(5000);
      expect(await aspect).toBe(2);
      expect(await aspectOf(viewer)).toBe(2);
      expect(takeScreenshot).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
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

  it('follows the viewer whose time people change, not the one they only look around in', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_ref);
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    v_new.emit('time_update', { time: 3_000 });
    await settle();
    sync.touch('reference');
    // its time is still the one we gave it
    v_ref.emit('time_update', { time: 103_000 });
    await settle();
    expect(sync.leader).toBe('new');
    v_ref.emit('time_update', { time: 108_000 });
    await settle();
    expect(sync.leader).toBe('reference');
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

  it('is ahead while the leader plays by the time the follower takes to draw, and exact when it stops', async () => {
    let now = 0;
    const sync = new TimeSync({ align: 'same', now: () => now });
    const ms = 1_000_000n;
    const v_new = fakeViewer({ log_time: ['timestamp', 0n, 10_000n * ms] }), v_ref = fakeViewer({ log_time: ['timestamp', 0n, 10_000n * ms] });
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    // it draws 80 ms later
    v_ref.setTime.mockImplementation(async options => {
      v_ref.calls.push(options);
      now += 80;
      v_ref.emit('time_update', { time: Number(options.timestampNanos) });
    });
    v_new.emit('play');
    for (let t = 1000; t <= 2000; t += 100) {
      now = t;
      v_new.emit('time_update', { time: t * 1e6 });
      await settle();
    }
    expect(Number(v_ref.calls.at(-1).timestampNanos) / 1e6).toBeCloseTo(2080, 0);
    v_new.time = 2_000n * ms;
    v_new.emit('pause');
    await settle();
    await settle();
    expect(v_ref.calls.at(-1).timestampNanos).toBe(2_000n * ms);
    // paused, it follows as is
    now = 5000;
    v_new.emit('time_update', { time: 4_000 * 1e6 });
    await settle();
    expect(v_ref.calls.at(-1).timestampNanos).toBe(4_000n * ms);
  });

  it('seeks: the new recording, and the reference with it', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer({ log_time: ['timestamp', 0n, 9_000_000_000n] }), v_ref = fakeViewer({ log_time: ['timestamp', 100n, 9_000_000_100n] });
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    expect(await sync.seek(2)).toBe(true);
    await settle();
    expect(v_new.calls.at(-1)).toEqual({ timeline: 'log_time', timestampNanos: 2_000_000_000n, playState: 'paused' });
    expect(v_ref.calls.at(-1)).toEqual({ timeline: 'log_time', timestampNanos: 2_000_000_100n, playState: 'paused' });
  });

  it('seeks once the recording is loaded, to the last time asked', async () => {
    const sync = new TimeSync();
    expect(await sync.seek(1)).toBe(false);
    const timelines = {};
    const v_new = fakeViewer(timelines);
    await sync.attach('new', v_new);
    expect(await sync.seek(3)).toBe(false);
    timelines.log_time = ['timestamp', 0n, 1_000n];
    const options = { timeline: 'log_time', timestampNanos: 3_000_000_000n, playState: 'paused' };
    expect(await sync.loaded('new', await v_new.getState())).toEqual(options);
    // once
    expect(await sync.loaded('new', await v_new.getState())).toBeUndefined();
  });

  it("goes to a time of the reference's, and the new recording with it", async () => {
    // the reference started 5 s later, in the same log
    const ranges = { new: { log_time: ['timestamp', 0n, 60_000_000_000n] }, reference: { log_time: ['timestamp', 5_000_000_000n, 60_000_000_000n] } };
    const at = viewer => viewer.calls.at(-1).timestampNanos;
    for (const [align, new_] of [['start', 2_000_000_000n], ['same', 7_000_000_000n]]) {
      const sync = new TimeSync({ align });
      const v_new = fakeViewer(ranges.new), v_ref = fakeViewer(ranges.reference);
      await sync.attach('new', v_new);
      await sync.attach('reference', v_ref);
      await sync.loaded('new', await v_new.getState());
      await sync.loaded('reference', await v_ref.getState(), true);
      expect(await sync.seek(2, 'reference')).toBe(true);
      await settle();
      expect([at(v_new), at(v_ref)]).toEqual([new_, 7_000_000_000n]);
    }
  });

  it("goes to a time of the reference's once it's loaded, when timestamps are the same", async () => {
    const sync = new TimeSync({ align: 'same' });
    const v_new = fakeViewer({ log_time: ['timestamp', 0n, 60_000_000_000n] }), v_ref = fakeViewer({ log_time: ['timestamp', 5_000_000_000n, 60_000_000_000n] });
    sync.seek(2, 'reference');
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    // before we know where the reference starts
    expect((await sync.loaded('new', await v_new.getState())).timestampNanos).toBe(2_000_000_000n);
    expect((await sync.loaded('reference', await v_ref.getState(), true)).timestampNanos).toBe(7_000_000_000n);
    await settle();
    expect(v_new.calls.at(-1).timestampNanos).toBe(7_000_000_000n);
    expect(sync.wanted).toBeUndefined();
  });

  it('a time asked while the recording loads wins over where it starts, and where it was', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer({ log_time: ['timestamp', 0n, 1_000n] });
    await sync.attach('new', v_new);
    // it shows what has arrived already
    expect(await sync.seek(3)).toBe(true);
    sync.resumeAt(1);
    expect((await sync.loaded('new', await v_new.getState())).timestampNanos).toBe(3_000_000_000n);
  });

  it('starts the second recording loaded where the first one is', async () => {
    const sync = new TimeSync();
    const v_new = fakeViewer(timelines_new), v_ref = fakeViewer(timelines_ref);
    await sync.attach('new', v_new);
    await sync.attach('reference', v_ref);
    v_new.time = 9_000n;
    expect(await sync.loaded('reference', await v_ref.getState(), true)).toEqual({ timeline: 'log_time', timestampNanos: 109_000n, playState: 'paused' });
    expect(sync.leader).toBe('new');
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

  it('ends with the same cameras when the zoom goes on after the wheel', async () => {
    const { now, sleep } = clock();
    const a = fakeViewer('a', { position: [0, 0, 100] });
    const b = fakeViewer('b', { position: [0, 0, 100] });
    // Rerun eases the zoom for two seconds, much longer than the tail
    const sync = new CameraSync({ now, sleep: async ms => {
      await sleep(ms);
      if (now() <= 2000) a.blueprint = { ...a.blueprint, '/view/a/EyeControls3D': { EyeControls3D: { position: [0, 0, 100 - now() / 50] } } };
    }, interval: 100, tail: 300 });
    sync.attach('new', a);
    sync.attach('reference', b);
    await sync.touch('new');
    expect(eyeOf(a, 'a')).toEqual({ position: [0, 0, 60] });
    expect(eyeOf(b, 'b')).toEqual(eyeOf(a, 'a'));
  });

  it('stops when a viewer keeps its own camera', async () => {
    const { now, sleep } = clock();
    const sync = new CameraSync({ now, sleep, interval: 100, tail: 300 });
    const b = fakeViewer('b', { position: [5, 5, 5] });
    b.setBlueprint = async () => undefined;
    sync.attach('new', fakeViewer('a', { position: [1, 1, 1] }));
    sync.attach('reference', b);
    await sync.touch('new');
    expect(now()).toBeLessThan(10_000);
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
