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

const activeRecording = state => state?.recordings?.find(r => r.storeId === state.activeStoreId) ?? state?.recordings?.[0];

// The timelines of a viewer's active recording: { name: { type, start, end } }, from getState()
export const timelinesOf = state => {
  const recording = activeRecording(state);
  return Object.fromEntries((recording?.timelines ?? []).map(t => {
    const range = t.timeRange ?? t.time_range;
    return [t.name, { type: t.timeType ?? t.time_type ?? 'sequence', start: big(range?.start), end: big(range?.end) }];
  }));
};

// The active timeline's name, from getState()
export const activeTimelineOf = state => activeRecording(state)?.currentTime?.timeline;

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

// The timeline of the time messages were logged at: in MCAP files as Rerun reads them, and in Rerun's own .rrd
const LOG_TIMELINES = ['message_log_time', 'log_time'];

// `seconds` after the start of a recording, as setTime()'s options, on its log time (else its active timeline).
// undefined as long as we don't know where it starts. Not limited to its end: while a file loads, its timelines end at
// what has arrived, and Rerun accepts later times.
export const secondsAfterStart = (timelines, active, seconds) => {
  const timeline = LOG_TIMELINES.find(name => timelines?.[name]) ?? active;
  const { type, start } = timelines?.[timeline] ?? {};
  if (start === undefined || !Number.isFinite(seconds) || type === 'sequence') return undefined;
  return { timeline, [TIME_KEYS[type]]: start + BigInt(Math.round(Math.max(0, seconds) * 1e9)), playState: 'paused' };
};

// Do the two recordings share timestamps, without starting at the same one? Then "the same time" can mean two things:
// since the start of each, or the same timestamps (two replays of a log).
export const canAlignTimestamps = (a, b, timeline) => {
  const [x, y] = [a?.[timeline], b?.[timeline]];
  if ([x?.start, x?.end, y?.start, y?.end].includes(undefined)) return false;
  return x.start !== y.start && x.start <= y.end && y.start <= x.end;
};

// Keeps the viewers of the new and reference recordings at the same time. The leader's time and timeline are sent to
// the other, which stays paused and follows it, while it plays too. The follower takes the lead when people change its
// time or play it, not when they only use it (touch): moving its camera doesn't stop what plays. Its updates caused by
// us are ignored.
// While the leader plays, the follower gets the time the leader will have once the follower has drawn it: sent as is,
// it would always be a few frames late.
// viewers: { new: WebViewer, reference: WebViewer }, each attached once it's ready
export class TimeSync {
  constructor({ align = 'start', enabled = true, now = () => performance.now() } = {}) {
    this.align = align;
    this.enabled = enabled;
    this.now = now;
    this.leader = 'new';
    this.viewers = {};
    this.timelines = {};
    this.timeline = {};
    this.unsubscribe = {};
    this.pending = {};
    this.sending = {};
    // the last viewer people used, and the last times we gave each
    this.touched = undefined;
    this.given = { new: [], reference: [] };
    this.refreshing = null;
    // how fast the leader's time goes while it plays (its units per ms, 0 when it doesn't), and how long the follower
    // takes to draw a time we give it (ms)
    this.playing = false;
    this.rate = 0;
    this.seen = undefined;
    this.latency = 0;
    this.sent = undefined;
    // where seek() asked to go, until the recording is loaded: { seconds, side }
    this.wanted = undefined;
    this.sought = false;
    // the sides whose recording is loaded
    this.settled = {};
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
    if (side === this.leader) this.playing = activeRecording(state)?.playState === 'playing';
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
      viewer.on('play', () => {
        if (side !== this.leader && side === this.touched) this.lead(side);
        if (side === this.leader) this.playing = true;
      }),
      viewer.on('pause', () => this.onPause(side)),
    ];
    this.unsubscribe[side] = () => offs.forEach(off => typeof off === 'function' && off());
    // the follower joins the leader where it is
    const leader = this.viewers[this.leader];
    if (leader && this.leader !== side) {
      await this.refresh(this.leader);
      const time = activeRecording(await leader.getState())?.currentTime?.time;
      if (time !== undefined) this.send(this.leader, time);
    }
  }

  // Once a recording is loaded, its timelines are complete (`state`: its getState()). Returns where it starts, as
  // setTime()'s options: where seek() asked, or where the other one is, once `others` are loaded.
  async loaded(side, state, others) {
    this.timelines[side] = timelinesOf(state);
    this.timeline[side] = activeTimelineOf(state);
    this.settled[side] = true;
    const leader = this.other(side);
    if (others && this.enabled && this.wanted?.side !== side) {
      this.leader = leader;
      const time = activeRecording(await this.viewers[leader].getState())?.currentTime?.time;
      const options = followerTime({ time, timeline: this.timeline[leader], leader: this.timelines[leader], follower: this.timelines[side], align: this.align });
      return options && { ...options, playState: 'paused' };
    }
    this.leader = side;
    const options = secondsAfterStart(this.timelines[side], this.timeline[side], this.wanted?.seconds ?? NaN);
    this.arrived(side);
    if (!options) return undefined;
    this.timeline[side] = options.timeline;
    if (others) this.send(side, options.timestampNanos ?? options.durationNanos);
    return options;
  }

  // Goes to `seconds` after the start of the recording of `side`, paused, and the other follows. When only the other is
  // open, it goes to `seconds` after its own start. Before they are loaded, they go there once they are. Returns whether
  // it's there now.
  async seek(seconds, side = 'new') {
    const wanted = this.wanted = { seconds, side };
    this.sought = true;
    const sides = [side, this.other(side)];
    const at = sides.find(s => this.settled[s]) ?? sides.find(s => this.viewers[s]);
    if (!at) return false;
    if (!Object.keys(this.timelines[at] ?? {}).length) await this.refresh(at).catch(() => undefined);
    // another seek() came meanwhile, or it was closed
    if (this.wanted !== wanted || !this.viewers[at]) return false;
    const options = secondsAfterStart(this.timelines[at], this.timeline[at], seconds);
    if (this.settled[at]) this.arrived(at);
    if (!options) return false;
    this.lead(at);
    this.playing = false;
    this.timeline[at] = options.timeline;
    await this.viewers[at].setTime(options);
    this.send(at, options.timestampNanos ?? options.durationNanos);
    return true;
  }

  // The recording of `side` is where seek() asked. With the same timestamps, the other one knows better where the time
  // of its own events is: it's still wanted there once it's loaded.
  arrived(side) {
    const { side: wanted } = this.wanted ?? {};
    if (this.align === 'same' && wanted && wanted !== side && this.viewers[wanted]) return;
    this.wanted = undefined;
  }

  // Goes there once the recording is loaded, unless someone asked for another time
  resumeAt(seconds) {
    this.wanted ??= { seconds };
  }

  // How long after the start of its recording the leader is, in seconds, for seek()
  async position() {
    const viewer = this.viewers[this.leader] ?? this.viewers[this.other(this.leader)];
    const state = await viewer?.getState();
    const { timeline, time } = activeRecording(state)?.currentTime ?? {};
    const { type, start } = timelinesOf(state)[timeline] ?? {};
    return time === undefined || start === undefined || type === 'sequence' ? undefined : Number(big(time) - start) / 1e9;
  }

  async pause() {
    if (this.playing) await this.viewers[this.leader]?.setTime({ playState: 'paused' });
  }

  // From the start, both together
  async play() {
    const side = this.leader;
    const { type, start } = this.timelines[side]?.[this.timeline[side]] ?? {};
    if (start !== undefined) await this.viewers[side]?.setTime({ timeline: this.timeline[side], [TIME_KEYS[type]]: start, playState: 'playing' });
  }

  detach(side) {
    this.unsubscribe[side]?.();
    delete this.unsubscribe[side];
    delete this.viewers[side];
    delete this.timelines[side];
    delete this.timeline[side];
    delete this.settled[side];
  }

  // Someone uses this viewer (pointer, wheel, keys)
  touch(side) {
    this.touched = side;
  }

  lead(side) {
    if (side === this.leader || !this.viewers[side]) return;
    const before = this.viewers[this.leader];
    this.leader = side;
    this.playing = false;
    this.rate = 0;
    this.seen = undefined;
    delete this.pending[side];
    if (this.enabled) before?.setTime({ playState: 'paused' }).catch(() => undefined);
  }

  setEnabled(enabled) {
    this.enabled = enabled;
  }

  setAlign(align) {
    this.align = align;
  }

  async onTimeline(side, event) {
    if (side !== this.leader && side === this.touched && event?.timeline !== this.timeline[this.leader]) this.lead(side);
    if (side !== this.leader) return;
    this.timeline[side] = event?.timeline ?? this.timeline[side];
    // newer data may have arrived since: their ranges
    await Promise.all([this.refresh(side), this.refresh(this.other(side))]);
    if (event?.time !== undefined) this.send(side, event.time);
  }

  onTime(side, time) {
    // events say times as doubles: rounded
    const ours = this.given[side].some(given => Math.abs(Number(given) - Number(time)) <= 0.5 + 1e-15 * Math.abs(Number(given)));
    if (side !== this.leader && side === this.touched && !ours) this.lead(side);
    if (side !== this.leader) {
      // it draws it: usually one frame after we asked
      if (ours && this.sent !== undefined) {
        const took = this.now() - this.sent;
        this.latency = this.latency ? 0.7 * this.latency + 0.3 * took : took;
      }
      this.sent = undefined;
      return;
    }
    this.measureRate(Number(time));
    this.send(side, time);
  }

  // The follower may be a little ahead: it goes where the leader stopped
  async onPause(side) {
    if (side !== this.leader) return;
    this.playing = false;
    this.rate = 0;
    this.seen = undefined;
    const time = activeRecording(await this.viewers[side]?.getState())?.currentTime?.time;
    if (time !== undefined && !this.playing) this.send(side, time);
  }

  measureRate(time) {
    const at = this.now();
    const elapsed = at - (this.seen?.at ?? at);
    const rate = elapsed > 0 ? (time - this.seen.time) / elapsed : 0;
    this.seen = { time, at };
    // back to the start (it loops), or moved by hand
    const smooth = rate > 0 && this.rate > 0 && rate < 4 * this.rate;
    this.rate = rate <= 0 ? 0 : smooth ? 0.7 * this.rate + 0.3 * rate : rate;
  }

  // Where the leader will be once the follower has drawn it
  ahead(time) {
    if (!this.playing || !this.rate || !this.seen) return time;
    const { end } = this.timelines[this.leader]?.[this.timeline[this.leader]] ?? {};
    const later = big(Number(time) + this.rate * Math.min(this.now() - this.seen.at + this.latency, 1000));
    return end !== undefined && later > end ? end : later;
  }

  // One setTime() at a time per follower: the latest time waits for the one sent before
  send(side, time) {
    const follower = this.other(side);
    const viewer = this.viewers[follower];
    if (!this.enabled || !viewer) return;
    const timeline = this.timeline[side];
    const optionsAt = t => followerTime({ time: t, timeline, leader: this.timelines[side], follower: this.timelines[follower], align: this.align });
    if (!optionsAt(time)) {
      // what we know of the timelines is older than the data
      if (!this.refreshing) this.refreshAll().then(() => {
        if (this.timeline[side] && this.timelines[follower]?.[this.timeline[side]]) this.send(side, time);
      });
      return;
    }
    this.pending[follower] = () => ({ ...optionsAt(this.ahead(time)), playState: 'paused' });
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
        const options = call();
        const given = options.timestampNanos ?? options.durationNanos ?? options.sequence;
        this.given[follower] = [...this.given[follower].slice(-9), given];
        this.sent = this.playing ? this.sent ?? this.now() : undefined;
        await viewer.setTime(options);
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

// The box around 3D points ([x, y, z] arrays). Points farther out than a third of the box of the others (98% of them, on
// each axis) are left out: a few stray points don't zoom out.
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
  const ranges = axes.map(axis => {
    const values = Float64Array.from(axis).sort();
    const at = q => values[Math.round(q * (values.length - 1))];
    const [low, high] = [at(0.01), at(0.99)];
    const margin = (high - low) / 3;
    return [Math.max(values[0], low - margin), Math.min(values.at(-1), high + margin)];
  });
  return { min: ranges.map(r => r[0]), max: ranges.map(r => r[1]) };
};

const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const normalize = a => a.map(x => x / Math.hypot(...a));

// Where cameras look, z up (ROS' convention). Above: it leans a little, straight down, "up" would be undefined.
// Otherwise like Rerun's first view.
const DIRECTIONS = { above: [0, 0.12, -1], default: [0.25, 0.75, -0.25] };
// Rerun's 3D views, vertically (Eye::DEFAULT_FOV_Y)
const HALF_HEIGHT = Math.tan((55 / 2) * Math.PI / 180);

// The camera that sees the whole box in a view of this shape (width / height), with a little room around it
export const eyeSeeing = ({ min, max }, { aspect = 1, camera } = {}) => {
  const target = [0, 1, 2].map(a => (min[a] + max[a]) / 2);
  const forward = normalize(DIRECTIONS[camera] ?? DIRECTIONS.default);
  const right = normalize(cross(forward, [0, 0, 1]));
  const up = cross(right, forward);
  let distance = 0.5;
  for (let corner = 0; corner < 8; corner++) {
    const p = [0, 1, 2].map(a => (corner >> a & 1 ? max[a] : min[a]) - target[a]);
    const half = Math.max(Math.abs(dot(p, right)) / aspect, Math.abs(dot(p, up)));
    distance = Math.max(distance, 1.06 * half / HALF_HEIGHT - dot(p, forward));
  }
  return { kind: 'Orbital', position: target.map((t, a) => t - distance * forward[a]), look_target: target, eye_up: [0, 0, 1] };
};

const views3dOf = state => (state?.views ?? []).filter(v => v.class === '3D');

// The blueprint, with these 3D views seen from `eye`
export const withEye = (blueprint, views, eye) => {
  const patched = { ...blueprint };
  for (const view of views) {
    const key = `/view/${view.viewId}/EyeControls3D`;
    patched[key] = { ...patched[key], EyeControls3D: { ...patched[key]?.EyeControls3D, ...eye } };
  }
  return patched;
};

// Transforms, as getTransformGraph() gives them: rows of [r r r t]
const applied = (m, p) => m.slice(0, 3).map(row => dot(row, p) + row[3]);
const product = (a, b) => a.slice(0, 3).map(row => [0, 1, 2, 3].map(j => row[0] * b[0][j] + row[1] * b[1][j] + row[2] * b[2][j] + (j === 3 ? row[3] : 0)));
const inverse = m => {
  const [a, b, c] = m;
  const det = dot(a, cross(b, c));
  if (!det) return undefined;
  const columns = [cross(b, c), cross(c, a), cross(a, b)].map(column => column.map(x => x / det));
  const t = [a[3], b[3], c[3]];
  return [0, 1, 2].map(i => { const row = columns.map(column => column[i]); return [...row, -dot(row, t)]; });
};
const IDENTITY = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]];

// The transform from a frame to another, or undefined when nothing links them (Rerun doesn't draw it either)
export const transformBetween = (graph, frame, target) => {
  if (frame === target) return IDENTITY;
  const parents = new Map((graph?.edges ?? []).map(edge => [edge.child, edge]));
  // each frame above this one, and the transform to it
  const above = from => {
    const found = new Map([[from, IDENTITY]]);
    let transform = IDENTITY;
    for (let edge = parents.get(from); edge && !found.has(edge.parent); edge = parents.get(edge.parent)) {
      // entities are where their parent is, unless a transform was logged
      const next = edge.source?.kind === 'implicit_hierarchy' ? IDENTITY : edge.source?.parent_from_child;
      if (!next) break;
      transform = product(next, transform);
      found.set(edge.parent, transform);
    }
    return found;
  };
  const [ours, theirs] = [above(frame), above(target)];
  for (const [common, transform] of ours) {
    if (!theirs.has(common)) continue;
    const back = inverse(theirs.get(common));
    return back && product(back, transform);
  }
  return undefined;
};

const SHAPES = ['Points3D:positions', 'LineStrips3D:strips'];
const POSE = ['CoordinateFrame:frame', 'InstancePoses3D:translations'];

// The box around what a viewer's 3D views show, at its time cursor and at the end of the recording: maps grow.
// undefined when it has no points or lines (we'd rather leave Rerun's own first view)
export const sceneBounds = async viewer => {
  const [state, schema, { graph }, { blueprint }] = await Promise.all([
    viewer.getState(), viewer.getRecordingSchema(), viewer.getTransformGraph({ frameFilter: 'all', includeTransforms: true }), viewer.getBlueprint({ kind: 'recording' }),
  ]);
  const view = views3dOf(state)[0];
  if (!view) return undefined;
  const context = viewer.viewContext(view.viewId);
  const read = async (path, names, at) => (await context.latestAt(path, names, at).catch(() => undefined))?.components ?? {};
  const entities = await Promise.all((schema?.entities ?? [])
    .map(({ entityPath: path, components = [] }) => ({ path, names: components.map(c => c.component) }))
    .filter(({ names }) => SHAPES.some(shape => names.includes(shape)))
    .map(async ({ path, names }) => {
      const now = await read(path, [...SHAPES, ...POSE].filter(name => names.includes(name)));
      return { path, names, now, frame: now[POSE[0]]?.[0] ?? `tf#${path}`, offset: now[POSE[1]]?.[0] ?? [0, 0, 0] };
    }));
  // the frame the view shows: like Rerun, its origin's when it links to the data, else the data's root frame
  const targets = [blueprint?.[`/view/${view.viewId}/SpatialInformation`]?.SpatialInformation?.target_frame, `tf#${view.origin}`, ...rootFrames(graph)];
  const target = targets.find(to => to && entities.some(({ frame }) => transformBetween(graph, frame, to)));
  if (!target) return undefined;

  const timeline = activeTimelineOf(state);
  const { type, end } = timelinesOf(state)[timeline] ?? {};
  const now = activeRecording(state)?.currentTime?.time;
  const at_end = end !== undefined && now !== undefined && big(now) !== end ? { timeline, [TIME_KEYS[type]]: end } : undefined;
  const clouds = await Promise.all(entities.map(async ({ path, names, now: shape_now, frame, offset }) => {
    const transform = transformBetween(graph, frame, target);
    if (!transform) return [];
    // we know the frames where they are now: that's also where they end if they don't move
    const same = transform.every((row, i) => row.every((x, j) => x === IDENTITY[i][j]));
    const shapes = [shape_now, ...at_end && same ? [await read(path, SHAPES.filter(name => names.includes(name)), at_end)] : []];
    const points = shapes.flatMap(shape => [...shape[SHAPES[0]] ?? [], ...(shape[SHAPES[1]] ?? []).flat()]);
    return same && !offset.some(Boolean) ? points : points.map(p => applied(transform, offset.map((x, a) => x + p[a])));
  }));
  return boundsOf(clouds);
};

// `promise`'s value, or undefined if it isn't there after `ms`
export const within = (promise, ms) => {
  let timer;
  return Promise.race([promise, new Promise(resolve => { timer = setTimeout(resolve, ms); })]).finally(() => clearTimeout(timer));
};

// The shape of a viewer's 3D view (width / height): only a screenshot says it, whatever the layout. On some machines
// (seen in CI) takeScreenshot never answers: we don't ask this viewer again, and suppose our layout (withMain3D).
const SCREENSHOT_TIMEOUT = 5000;
const TITLE_AND_TIME = 70; // pixels of the view's title and the collapsed time panel
const no_screenshots = new WeakSet();
export const aspectOf = async viewer => {
  const { views = [] } = await viewer.getState() ?? {};
  const view = views3dOf({ views })[0];
  if (!view) return undefined;
  const png = no_screenshots.has(viewer) ? undefined
    : await within(viewer.takeScreenshot({ viewId: view.viewId, maxSize: 256 }), SCREENSHOT_TIMEOUT);
  if (!png) {
    no_screenshots.add(viewer);
    const { clientWidth = 0, clientHeight = 0 } = viewer.canvas ?? {};
    const width = views.length > 1 ? clientWidth * 2 / 3 : clientWidth;
    return width / Math.max(clientHeight - TITLE_AND_TIME, 1) || undefined;
  }
  const header = new DataView(png.buffer, png.byteOffset, png.byteLength);
  return header.getUint32(16) / header.getUint32(20) || undefined;
};

// Sees the 3D views of a viewer from `eye`. Returns whether it has any.
export const lookFrom = async (viewer, eye) => {
  const [state, { blueprint }] = await Promise.all([viewer.getState(), viewer.getBlueprint({ kind: 'recording' })]);
  const views = views3dOf(state);
  if (views.length) await viewer.setBlueprint(withEye(blueprint, views, eye), { kind: 'recording' });
  return views.length > 0;
};

// Where a viewer's first 3D view is seen from. undefined for Rerun's first view, that nobody moved yet
export const eyeOf = async viewer => {
  const [state, { blueprint }] = await Promise.all([viewer.getState(), viewer.getBlueprint({ kind: 'recording' })]);
  return eyesOf(blueprint, views3dOf(state))[0];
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

// Once a recording is loaded: withMain3D's layout unless its blueprint says one (`main3d`), and the data's frames
// (showDataFrames), written together: with CPU rendering, each call to the viewer takes a frame, 0.1 to 0.5 s.
export const layOut = async (viewer, { target_frame, main3d = true } = {}) => {
  const [state, { blueprint }, { graph }] = await Promise.all([
    viewer.getState(), viewer.getBlueprint({ kind: 'recording' }), viewer.getTransformGraph({ frameFilter: 'named' }),
  ]);
  const laid_out = main3d ? withMain3D(blueprint, state, globalThis.crypto?.randomUUID?.() ?? '6f1f6f9e-0000-4000-8000-000000000001') : undefined;
  const missing = viewsMissingFrame(state, blueprint);
  const frame = missing.length ? target_frame ?? rootFrames(graph)[0] : undefined;
  if (!laid_out && !frame) return;
  const patched = laid_out ?? blueprint;
  await viewer.setBlueprint(frame ? withTargetFrame(patched, missing, frame) : patched, { kind: 'recording' });
};

// Cameras ------------------------------------------------------------------------------------------------------------
// Rerun's JS API has no camera event, but a 3D view's camera is in the blueprint (/view/<id>/EyeControls3D) once
// someone moved it, and Rerun writes it there while they drag. So while people use one viewer, CameraSync reads its
// blueprint a few times per second and gives the other viewer's 3D views the same cameras, with setBlueprint(): it
// replaces the whole blueprint, the other's own with only its cameras changed. The 3D views are paired in order.

const eyeKey = view => `/view/${view.viewId}/EyeControls3D`;

// The cameras of these 3D views, in order: undefined for a view nobody moved yet (Rerun's default)
export const eyesOf = (blueprint, views) => views.map(view => blueprint?.[eyeKey(view)]?.EyeControls3D);

// Rerun stores 32-bit floats: what it reads back differs in the last digits from what it was given
const close = (a, b) => {
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => close(v, b[i]));
  if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) <= 1e-4 * Math.max(1, Math.abs(a), Math.abs(b));
  return a === b;
};
export const sameEye = (a, b) => {
  const keys = new Set([...Object.keys(a ?? {}), ...Object.keys(b ?? {})]);
  return [...keys].every(key => close(a?.[key], b?.[key]));
};

// The blueprint, its 3D views seen from `eyes` (the other viewer's, in the same order). undefined if nothing changes.
export const withEyes = (blueprint, views, eyes) => {
  let patched;
  views.forEach((view, i) => {
    const eye = eyes?.[i];
    if (!eye) return;
    const key = eyeKey(view);
    const current = blueprint?.[key]?.EyeControls3D;
    const next = { ...current, ...eye };
    if (current && sameEye(current, next)) return;
    patched ??= { ...blueprint };
    patched[key] = { ...blueprint?.[key], EyeControls3D: next };
  });
  return patched;
};

export class CameraSync {
  // interval: between two reads of the leader's cameras (ms); tail: how long after the last input they're read
  // (zooming with the wheel, cameras that ease into place)
  constructor({ enabled = true, interval = 60, tail = 800, now = () => Date.now(), sleep = ms => new Promise(r => setTimeout(r, ms)) } = {}) {
    this.enabled = enabled;
    this.interval = interval;
    this.tail = tail;
    this.now = now;
    this.sleep = sleep;
    this.viewers = {};
    this.views = {};
    this.pending = {};
    this.sending = {};
    this.leader = 'new';
    this.down = false;
    this.until = 0;
    this.running = null;
    this.last = undefined;
  }

  other(side) {
    return side === 'new' ? 'reference' : 'new';
  }

  attach(side, viewer) {
    this.viewers[side] = viewer;
    delete this.views[side];
  }

  detach(side) {
    delete this.viewers[side];
    delete this.views[side];
  }

  setEnabled(enabled) {
    this.enabled = enabled;
    this.last = undefined;
  }

  // Someone uses this viewer (pointer down, wheel, keys): its cameras lead while they do, and `tail` ms more.
  // Returns the loop that copies them, for tests.
  touch(side, { down } = {}) {
    if (!this.enabled || !this.viewers[side]) return this.running;
    if (side !== this.leader) {
      this.leader = side;
      this.last = undefined;
    }
    if (down !== undefined) this.down = down;
    this.until = this.now() + this.tail;
    if (!this.running) this.running = this.run().finally(() => { this.running = null; });
    return this.running;
  }

  release() {
    this.down = false;
    this.until = this.now() + this.tail;
  }

  async viewsOf(side) {
    if (!this.views[side]) this.views[side] = views3dOf(await this.viewers[side].getState());
    return this.views[side];
  }

  async run() {
    // views can change between two uses (layouts people edit): read them again
    this.views = {};
    // After the last input, until both agree: Rerun eases the wheel's zoom over many frames, and the slower it draws
    // the longer it takes. `checks`: so that we stop even if a viewer refuses a camera.
    for (let checks = 0; this.enabled && checks < 30;) {
      const used = this.down || this.now() < this.until;
      checks = used ? 0 : checks + 1;
      try {
        if (used) await this.step();
        else if (await this.agree()) return;
      } catch {
        // a viewer stopped, or isn't ready
      }
      await this.sleep(this.interval);
    }
  }

  // Whether the leader's cameras stopped moving and the follower has the same. Else it's sent them.
  async agree() {
    const [side, follower] = [this.leader, this.other(this.leader)];
    if (!this.viewers[side] || !this.viewers[follower]) return true;
    await this.sending[follower];
    const read = async s => {
      const [views, { blueprint }] = await Promise.all([this.viewsOf(s), this.viewers[s].getBlueprint({ kind: 'recording' })]);
      return eyesOf(blueprint, views);
    };
    const [eyes, theirs] = await Promise.all([read(side), read(follower)]);
    if (!eyes.some(Boolean)) return true;
    const key = JSON.stringify(eyes);
    const still = key === this.last;
    this.last = key;
    // views they don't both have can't agree
    const same = eyes.every((eye, i) => !eye || i >= this.views[follower].length || sameEye({ ...theirs[i], ...eye }, theirs[i]));
    if (!same) this.send(follower, eyes);
    return still && same;
  }

  async step() {
    const side = this.leader;
    const viewer = this.viewers[side];
    if (!viewer || !this.viewers[this.other(side)]) return;
    const [views, { blueprint }] = await Promise.all([this.viewsOf(side), viewer.getBlueprint({ kind: 'recording' })]);
    const eyes = eyesOf(blueprint, views);
    if (!eyes.some(Boolean)) return;
    const key = JSON.stringify(eyes);
    if (key === this.last) return;
    this.last = key;
    this.send(this.other(side), eyes);
  }

  // One setBlueprint() at a time per follower: the latest cameras wait for the ones sent before
  send(side, eyes) {
    this.pending[side] = eyes;
    if (this.sending[side]) return this.sending[side];
    const next = async () => {
      while (this.pending[side]) {
        const call = this.pending[side];
        delete this.pending[side];
        const viewer = this.viewers[side];
        if (!viewer) continue;
        try {
          const [views, { blueprint }] = await Promise.all([this.viewsOf(side), viewer.getBlueprint({ kind: 'recording' })]);
          const patched = withEyes(blueprint, views, call);
          if (patched) await viewer.setBlueprint(patched, { kind: 'recording' });
        } catch {
          // stopped, or the blueprint changed meanwhile: the next cameras will tell
        }
      }
    };
    this.sending[side] = next().finally(() => { this.sending[side] = null; });
    return this.sending[side];
  }

  dispose() {
    this.enabled = false;
    this.viewers = {};
    this.pending = {};
  }
}
