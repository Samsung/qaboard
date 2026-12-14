// What the recording viewer (RecordingViewer.jsx) computes without the Rerun viewer: where the time cursor of one
// recording is on the other's timeline, which coordinate frame the 3D views should show, and a controller that keeps
// two viewers at the same time. Pure functions, and a controller that only calls the viewers' methods: tested with fakes.

// The timeline's unit, as setTime() takes it
const TIME_KEYS = { sequence: 'sequence', duration: 'durationNanos', timestamp: 'timestampNanos' };

const big = value => {
  if (value === undefined || value === null) return undefined;
  if (typeof value === 'bigint') return value;
  const number = Number(value);
  return Number.isFinite(number) ? BigInt(Math.round(number)) : undefined;
};

// The timelines of a viewer's active recording: { name: { type, start, end } }, from getState()
export const timelinesOf = state => {
  const recording = state?.recordings?.find(r => r.storeId === state.activeStoreId) ?? state?.recordings?.[0];
  return Object.fromEntries((recording?.timelines ?? []).map(t => {
    const range = t.timeRange ?? t.time_range;
    return [t.name, { type: t.timeType ?? t.time_type ?? 'sequence', start: big(range?.start), end: big(range?.end) }];
  }));
};

// The active timeline's name, from getState()
export const activeTimelineOf = state => {
  const recording = state?.recordings?.find(r => r.storeId === state.activeStoreId) ?? state?.recordings?.[0];
  return recording?.currentTime?.timeline;
};

// Where `time` on the leader's timeline is on the follower's, as setTime()'s options, or undefined if the follower
// doesn't have that timeline.
// - align 'start': the same time since the start of each recording (runs of the same sequence that were recorded at
//   different times, or whose clocks start at the moment they ran),
// - align 'same': the same value (both recordings replay the same log, with its timestamps).
export const followerTime = ({ time, timeline, leader, follower, align = 'start' }) => {
  const from = leader?.[timeline];
  const to = follower?.[timeline];
  const value = big(time);
  if (!to || value === undefined) return undefined;
  let mapped = value;
  if (align === 'start' && from?.start !== undefined && to.start !== undefined) mapped = value - from.start + to.start;
  // not before the follower's own start: it would show nothing there. After its end (as far as it's loaded) is fine:
  // it shows its latest data
  if (to.start !== undefined && mapped < to.start) mapped = to.start;
  const key = TIME_KEYS[to.type] ?? 'sequence';
  return { timeline, [key]: mapped };
};

// Frames named in the data (ROS' tf, Foxglove's FrameTransform...) that are the root of a tree of transforms, the best
// first: map, world, odom..., then the one with the most frames under it. Rerun's 3D views show the entity paths' own
// frame by default, where these trees aren't attached: their contents are then reported as having "no transform
// path" to it, and aren't drawn.
const PREFERRED_ROOTS = ['map', 'world', 'odom', 'earth', 'base_link'];
export const rootFrames = graph => {
  const frames = (graph?.frames ?? []).filter(f => f.kind === 'named').map(f => f.id);
  const edges = (graph?.edges ?? []).filter(e => frames.includes(e.parent) || frames.includes(e.child));
  const children = new Map();
  for (const { parent, child } of edges) children.set(parent, [...(children.get(parent) ?? []), child]);
  const has_parent = new Set(edges.map(e => e.child));
  const size = (frame, seen = new Set()) => {
    if (seen.has(frame)) return 0;
    seen.add(frame);
    return 1 + (children.get(frame) ?? []).reduce((n, c) => n + size(c, seen), 0);
  };
  const roots = frames.filter(f => children.has(f) && !has_parent.has(f));
  const rank = f => {
    const i = PREFERRED_ROOTS.indexOf(f.replace(/^\//, '').toLowerCase());
    return i < 0 ? PREFERRED_ROOTS.length : i;
  };
  return roots.sort((a, b) => rank(a) - rank(b) || size(b) - size(a) || a.localeCompare(b));
};

// The 3D views that can't show the data's frames: those of the "no transform path ... to the view's target frame
// ("tf#/...")" reports, whose blueprint doesn't choose a target frame
const ENTITY_TARGET = /target frame \(\\?"tf#/;
export const viewsMissingFrame = (state, blueprint) => (state?.views ?? []).filter(view =>
  view.class === '3D'
  && (view.reports ?? []).some(r => ENTITY_TARGET.test(r.summary ?? ''))
  && !blueprint?.[`/view/${view.viewId}/SpatialInformation`]?.SpatialInformation?.target_frame
);

// The blueprint, with these 3D views showing `frame`. setBlueprint() replaces the whole blueprint: we send it all.
export const withTargetFrame = (blueprint, views, frame) => {
  const patched = { ...blueprint };
  for (const view of views) {
    const key = `/view/${view.viewId}/SpatialInformation`;
    patched[key] = { ...patched[key], SpatialInformation: { ...patched[key]?.SpatialInformation, target_frame: frame } };
  }
  return patched;
};

// Shows the data's frames in the 3D views that show nothing of them: `frame` if given (qaboard.yaml's target_frame),
// else the root of the data's frames. Returns the frame chosen, or undefined if nothing changed.
export const showDataFrames = async (viewer, frame) => {
  const [state, { blueprint }] = await Promise.all([viewer.getState(), viewer.getBlueprint({ kind: 'recording' })]);
  const views = viewsMissingFrame(state, blueprint);
  if (!views.length) return undefined;
  const target = frame ?? rootFrames((await viewer.getTransformGraph({ frameFilter: 'named' })).graph)[0];
  if (!target) return undefined;
  await viewer.setBlueprint(withTargetFrame(blueprint, views, target), { kind: 'recording' });
  return target;
};

// Where a viewer starts, as setTime()'s options: at the 'start' or the 'end' of its active timeline, or `seconds` after
// its start (timestamp and duration timelines; frames for sequences). undefined: Rerun's default, playing from the start
export const initialTime = (timelines, timeline, at) => {
  const t = timelines?.[timeline];
  if (at === undefined || at === null || !t || t.start === undefined) return undefined;
  const key = TIME_KEYS[t.type] ?? 'sequence';
  let value;
  if (at === 'start') value = t.start;
  else if (at === 'end') value = t.end ?? t.start;
  else {
    const number = Number(at);
    if (!Number.isFinite(number)) return undefined;
    value = t.start + (key === 'sequence' ? BigInt(Math.round(number)) : BigInt(Math.round(number * 1e9)));
    if (t.end !== undefined && value > t.end) value = t.end;
  }
  return { timeline, [key]: value, playState: 'paused' };
};

// Keeps the viewers of the new and reference recordings at the same time. The leader is the viewer people last used:
// its time and timeline are sent to the other, which stays paused and follows it, while it plays too. Its own updates,
// caused by us, are ignored.
// viewers: { new: WebViewer, reference: WebViewer }, each attached once it's ready
export class TimeSync {
  constructor({ align = 'start', enabled = true } = {}) {
    this.align = align;
    this.enabled = enabled;
    this.leader = 'new';
    this.viewers = {};
    this.timelines = {};
    this.timeline = {};
    this.unsubscribe = {};
    this.pending = {};
    this.sending = {};
    this.refreshing = null;
  }

  other(side) {
    return side === 'new' ? 'reference' : 'new';
  }

  async refresh(side) {
    const viewer = this.viewers[side];
    if (!viewer) return;
    const state = await viewer.getState();
    this.timelines[side] = timelinesOf(state);
    this.timeline[side] = activeTimelineOf(state) ?? this.timeline[side];
  }

  // Timelines and their ranges grow while recordings load: read them again, at most one at a time
  refreshAll() {
    if (!this.refreshing)
      this.refreshing = Promise.all(Object.keys(this.viewers).map(side => this.refresh(side).catch(() => undefined)))
        .finally(() => { this.refreshing = null; });
    return this.refreshing;
  }

  async attach(side, viewer) {
    this.detach(side);
    this.viewers[side] = viewer;
    await this.refresh(side);
    // the follower doesn't play on its own
    if (side !== this.leader && this.enabled) {
      try {
        await viewer.setTime({ playState: 'paused' });
      } catch {
        // no data yet
      }
    }
    const offs = [
      viewer.on('time_update', event => this.onTime(side, event?.time ?? event)),
      viewer.on('timeline_change', event => this.onTimeline(side, event)),
    ];
    this.unsubscribe[side] = () => offs.forEach(off => typeof off === 'function' && off());
    // the follower joins the leader where it is
    const leader = this.viewers[this.leader];
    if (leader && this.leader !== side) {
      await this.refresh(this.leader);
      const time = (await leader.getState())?.recordings?.find(Boolean)?.currentTime?.time;
      if (time !== undefined) this.send(this.leader, time);
    }
  }

  // Once a recording is loaded, its timelines are complete: the follower goes again where the leader is
  async resync() {
    await this.refreshAll();
    const leader = this.viewers[this.leader];
    if (!leader) return;
    const state = await leader.getState();
    const time = state?.recordings?.find(r => r.storeId === state.activeStoreId)?.currentTime?.time;
    if (time !== undefined) this.send(this.leader, time);
  }

  detach(side) {
    this.unsubscribe[side]?.();
    delete this.unsubscribe[side];
    delete this.viewers[side];
  }

  setLeader(side) {
    if (side === this.leader || !this.viewers[side]) return;
    this.leader = side;
  }

  setEnabled(enabled) {
    this.enabled = enabled;
  }

  setAlign(align) {
    this.align = align;
  }

  async onTimeline(side, event) {
    if (side !== this.leader) return;
    this.timeline[side] = event?.timeline ?? this.timeline[side];
    // newer data may have arrived since: their ranges
    await Promise.all([this.refresh(side), this.refresh(this.other(side))]);
    if (event?.time !== undefined) this.send(side, event.time);
  }

  onTime(side, time) {
    if (side !== this.leader) return;
    this.send(side, time);
  }

  // One setTime() at a time per follower: the latest time waits for the one sent before
  send(side, time) {
    const follower = this.other(side);
    const viewer = this.viewers[follower];
    if (!this.enabled || !viewer) return;
    const timeline = this.timeline[side];
    const options = followerTime({ time, timeline, leader: this.timelines[side], follower: this.timelines[follower], align: this.align });
    if (!options) {
      // what we know of the timelines is older than the data
      if (!this.refreshing) this.refreshAll().then(() => {
        if (this.timeline[side] && this.timelines[follower]?.[this.timeline[side]]) this.send(side, time);
      });
      return;
    }
    this.pending[follower] = { ...options, playState: 'paused' };
    if (this.sending[follower]) return;
    const next = async () => {
      const call = this.pending[follower];
      if (!call) {
        this.sending[follower] = false;
        return;
      }
      delete this.pending[follower];
      this.sending[follower] = true;
      try {
        await viewer.setTime(call);
      } catch {
        // e.g. the timeline isn't in its data yet: the next update will tell
      }
      await next();
    };
    next();
  }

  dispose() {
    for (const side of Object.keys(this.unsubscribe)) this.detach(side);
  }
}

// The box around 3D points ([x, y, z] arrays), without the farthest 1% on each side: stray points don't zoom out
export const boundsOf = clouds => {
  const axes = [[], [], []];
  for (const points of clouds) {
    const step = Math.max(1, Math.floor(points.length / 20000));
    for (let i = 0; i < points.length; i += step) {
      const p = points[i];
      if (!Array.isArray(p) && !ArrayBuffer.isView(p)) continue;
      for (let a = 0; a < 3; a++) if (Number.isFinite(p[a])) axes[a].push(p[a]);
    }
  }
  if (!axes[0].length) return undefined;
  const quantile = (values, q) => values[Math.min(values.length - 1, Math.max(0, Math.round(q * (values.length - 1))))];
  const sorted = axes.map(values => Float64Array.from(values).sort());
  return { min: sorted.map(v => quantile(v, 0.01)), max: sorted.map(v => quantile(v, 0.99)) };
};

// A camera above the box, looking down at its center, z up (ROS' convention), seeing all of it with Rerun's 3D field
// of view. It leans a little to the south: straight down, "up" would be undefined.
export const eyeAbove = ({ min, max }) => {
  const center = [0, 1, 2].map(a => (min[a] + max[a]) / 2);
  const extent = Math.max(max[0] - min[0], max[1] - min[1], 1e-3);
  const height = extent * 1.05;
  return {
    kind: 'Orbital',
    position: [center[0], center[1] - height * 0.12, max[2] + height],
    look_target: [center[0], center[1], min[2]],
    eye_up: [0, 0, 1],
  };
};

// The blueprint, with these 3D views seen from `eye`
export const withEye = (blueprint, views, eye) => {
  const patched = { ...blueprint };
  for (const view of views) {
    const key = `/view/${view.viewId}/EyeControls3D`;
    patched[key] = { ...patched[key], EyeControls3D: { ...patched[key]?.EyeControls3D, ...eye } };
  }
  return patched;
};

// The 3D views' points, as far as they're shown at the time cursor
const pointsOfView = async (viewer, viewId) => {
  const schema = await viewer.getRecordingSchema();
  const entities = (schema?.entities ?? [])
    .filter(e => (e.components ?? []).some(c => (c.component ?? c.descriptor) === 'Points3D:positions'))
    .map(e => e.entityPath);
  const context = viewer.viewContext(viewId);
  const clouds = await Promise.all(entities.map(path => context.latestAt(path, ['Points3D:positions'])
    .then(r => r?.components?.['Points3D:positions'] ?? []).catch(() => [])));
  return clouds;
};

// The box around the points of a viewer's 3D views, at its time cursor
export const pointBounds = async viewer => {
  const state = await viewer.getState();
  const views = (state?.views ?? []).filter(v => v.class === '3D');
  return boundsOf((await Promise.all(views.map(v => pointsOfView(viewer, v.viewId)))).flat());
};

// Sees the 3D views from above `bounds` (the same for both recordings: they're seen from the same place), else
// their own points. Returns the bounds it used.
export const viewFromAbove = async (viewer, bounds) => {
  const [state, { blueprint }] = await Promise.all([viewer.getState(), viewer.getBlueprint({ kind: 'recording' })]);
  const views = (state?.views ?? []).filter(v => v.class === '3D');
  if (!views.length) return undefined;
  const box = bounds ?? await pointBounds(viewer);
  if (!box) return undefined;
  await viewer.setBlueprint(withEye(blueprint, views, eyeAbove(box)), { kind: 'recording' });
  return box;
};

// The union of two boxes
export const unionOf = (a, b) => !a ? b : !b ? a : {
  min: a.min.map((v, i) => Math.min(v, b.min[i])),
  max: a.max.map((v, i) => Math.max(v, b.max[i])),
};

// A layout for a card: when the views Rerun suggests are one 3D view next to others (cameras, plots), the 3D view
// takes two thirds of the width, the others are stacked in the last third. undefined when that's not the case.
// newId: a UUID for the container of the others
export const withMain3D = (blueprint, state, newId) => {
  const root_id = blueprint?.['/viewport']?.ViewportBlueprint?.root_container;
  const root_key = `/container/${root_id}`;
  const root = blueprint?.[root_key]?.ContainerBlueprint;
  if (!root_id || !root) return undefined;
  const contents = root.contents ?? [];
  const views3d = (state?.views ?? []).filter(v => v.class === '3D').map(v => `/view/${v.viewId}`);
  if (views3d.length !== 1 || contents.length < 2 || !contents.includes(views3d[0])) return undefined;
  if (root.container_kind === 'Horizontal' && contents[0] === views3d[0] && root.col_shares?.[0] > 1) return undefined;
  const others = contents.filter(c => c !== views3d[0]);
  const patched = { ...blueprint };
  let side = others[0];
  if (others.length > 1) {
    side = `/container/${newId}`;
    patched[side] = { ContainerBlueprint: { container_kind: 'Vertical', contents: others, visible: true } };
  }
  patched[root_key] = { ...blueprint[root_key], ContainerBlueprint: { ...root, container_kind: 'Horizontal', contents: [views3d[0], side], col_shares: [2, 1] } };
  return patched;
};

// The layout of withMain3D in a viewer, if it applies. Returns whether it changed.
export const showMain3D = async viewer => {
  const [state, { blueprint }] = await Promise.all([viewer.getState(), viewer.getBlueprint({ kind: 'recording' })]);
  const patched = withMain3D(blueprint, state, globalThis.crypto?.randomUUID?.() ?? '6f1f6f9e-0000-4000-8000-000000000001');
  if (!patched) return false;
  await viewer.setBlueprint(patched, { kind: 'recording' });
  return true;
};
