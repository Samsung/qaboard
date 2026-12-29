// Intervals over a time axis: the geometry of drawing, moving, trimming and stacking them, without React or the DOM.
// An interval is { id, start, end }, in seconds, its end excluded (docs/design/annotations-editor.md).
//
// The limits edits stay in are { duration, frames? }. frames, for videos: { at(t): when the frame shown at t starts,
// next(t): when the next one does }. Every end is then the start of a frame, and an interval has one frame at least.

// A sound's interval is at least that long, in seconds
export const MIN_LENGTH = 0.001;
// Pointers: a drag starts after 4 pixels, ends are attracted from 8 (CSS pixels)
export const MIN_DRAG = 4;
export const SNAP_DISTANCE = 8;
// Two times that are the same: annotations keep microseconds, frames' timestamps are often rounded to the tenth of a ms
export const SAME_TIME = 1e-4;

const clamp = (x, min, max) => Math.min(Math.max(min, max), Math.max(min, x));
// as they're saved: to the microsecond
export const roundTime = t => Math.round(t * 1e6) / 1e6;

export const isTimed = region => Number.isFinite(region?.start) && Number.isFinite(region?.end) && region.end > region.start;
export const sameInterval = (a, b) => !!a && !!b && Math.abs(a.start - b.start) < 1e-6 && Math.abs(a.end - b.end) < 1e-6;
// Whether something shows at a time: always, without times
export const isDuring = (region, time) => !isTimed(region) || (time >= region.start - SAME_TIME && time < region.end - SAME_TIME);

// The closest start of a frame
const nearestFrame = (t, frames) => {
  if (!frames) return t;
  const before = frames.at(t), after = frames.next(t);
  return t - before <= after - t ? before : after;
};

// Inside the file, on frames, and long enough: `fixed`, the end that stays where it is when there's no room, 'start' or 'end'
export const fitInterval = ({ start, end }, { duration, frames }, fixed = 'start') => {
  const last = Math.max(0, duration);
  let a = clamp(nearestFrame(clamp(Math.min(start, end), 0, last), frames), 0, last);
  let b = clamp(nearestFrame(clamp(Math.max(start, end), 0, last), frames), 0, last);
  const after = t => Math.min(last, frames ? frames.next(t) : t + MIN_LENGTH);
  const before = t => Math.max(0, frames ? frames.at(t - SAME_TIME * 2) : t - MIN_LENGTH);
  const short = () => frames ? b <= a || b < after(a) - SAME_TIME : b - a < MIN_LENGTH - 1e-9;
  if (short()) {
    if (fixed === 'end') a = before(b);
    else b = after(a);
    // against an end of the file
    if (short()) [a, b] = fixed === 'end' ? [a, after(a)] : [before(b), b];
  }
  return { start: roundTime(a), end: roundTime(b) };
};

// The point `t` goes to, when one is close enough: { time, point } (point: null without one)
export const snapTo = (t, points, distance) => {
  let best = null;
  for (const point of points ?? [])
    if (Math.abs(point - t) <= distance && (best === null || Math.abs(point - t) < Math.abs(best - t))) best = point;
  return { time: best ?? t, point: best };
};

// Drawn from a to b, in any direction
export const drawInterval = (a, b, limits, { points, distance = 0 } = {}) => {
  const from = snapTo(a, points, distance);
  const to = snapTo(b, points, distance);
  return { ...fitInterval({ start: from.time, end: to.time }, limits, b < a ? 'end' : 'start'), point: to.point };
};

// Moved by some seconds, as long as before: the end that is the closest to a point goes to it
export const moveInterval = ({ start, end }, by, limits, { points, distance = 0 } = {}) => {
  const length = end - start;
  const a = snapTo(start + by, points, distance);
  const b = snapTo(end + by, points, distance);
  const with_end = b.point !== null && (a.point === null || Math.abs(b.point - end - by) < Math.abs(a.point - start - by));
  let from = with_end ? b.time - length : a.time;
  from = clamp(from, 0, limits.duration - length);
  // as many frames as before, when they all last as long
  if (limits.frames) from = nearestFrame(from, limits.frames);
  return { ...fitInterval({ start: from, end: from + length }, limits), point: with_end ? b.point : a.point };
};

// One end dragged to a time. Past the other end, they switch
export const resizeInterval = ({ start, end }, edge, to, limits, { points, distance = 0 } = {}) => {
  const at = snapTo(to, points, distance);
  const fixed = edge === 'start' ? end : start;
  return { ...fitInterval({ start: at.time, end: fixed }, limits, at.time > fixed ? 'start' : edge === 'start' ? 'end' : 'start'), point: at.point };
};

// The intervals that start where this one ends (or end where it starts): their shared end can move as one
export const touching = (intervals, { id, start, end }, edge) => intervals.find(other => other.id !== id && isTimed(other)
  && (edge === 'start' ? Math.abs(other.end - start) < SAME_TIME : Math.abs(other.start - end) < SAME_TIME)) ?? null;

// ... to a time, that leaves both some length: [the interval, the other]
export const moveBoundary = (interval, other, edge, to, limits, snapping = {}) => {
  const [first, second] = edge === 'end' ? [interval, other] : [other, interval];
  const at = snapTo(to, snapping.points, snapping.distance ?? 0);
  const low = fitInterval({ start: first.start, end: first.start }, limits).end;
  const high = fitInterval({ start: second.end, end: second.end }, limits, 'end').start;
  const time = roundTime(clamp(nearestFrame(at.time, limits.frames), low, high));
  const changed = [{ ...first, end: time }, { ...second, start: time }];
  return { intervals: edge === 'end' ? changed : changed.reverse(), point: at.point };
};

// What ends are attracted to: the ends of the other intervals, those of the file, the playhead...
export const snapPoints = (intervals, { except, duration, others = [] }) => [
  0, duration, ...others.filter(Number.isFinite),
  ...intervals.filter(interval => interval.id !== except && isTimed(interval)).flatMap(({ start, end }) => [start, end]),
];

// Where a copy goes: right after it, else before it, else over it
export const nextTo = ({ start, end }, limits) => {
  const length = end - start;
  if (end + length <= limits.duration + SAME_TIME) return fitInterval({ start: end, end: end + length }, limits);
  if (start - length >= -SAME_TIME) return fitInterval({ start: start - length, end: start }, limits, 'end');
  return fitInterval({ start, end }, limits);
};

// In the order people go through them: as they start, the longest first, and what has no time before the others
const start_of = region => isTimed(region) ? region.start : -1;
const end_of = region => isTimed(region) ? region.end : Infinity;
export const byTime = (a, b) => start_of(a) - start_of(b) || end_of(b) - end_of(a);

// The next (by: 1) or previous (-1) one, around the ends. Without one selected: the first from the playhead, or before it
export const stepInterval = (regions, selected, by, time = 0) => {
  const ordered = [...regions].sort(byTime);
  if (ordered.length === 0) return null;
  const index = ordered.findIndex(region => region.id === selected);
  if (index >= 0) return ordered.at((index + by) % ordered.length);
  return by > 0 ? ordered.find(region => start_of(region) >= time - SAME_TIME) ?? ordered[0]
    : ordered.findLast(region => start_of(region) <= time) ?? ordered.at(-1);
};

// What a click at a time selects: the shortest there, then the next one at each click
export const pickAt = (intervals, time, selected) => {
  const there = intervals.filter(interval => isTimed(interval) && isDuring(interval, time)).sort((a, b) => (a.end - a.start) - (b.end - b.start));
  if (there.length === 0) return null;
  return there[(there.findIndex(interval => interval.id === selected) + 1) % there.length];
};

// Which lane each interval is in, so that they don't overlap: { of: { [id]: lane }, count, times }.
// previous: the lanes before a change. Those that didn't change stay where they are, what moved goes where there's room.
export const assignLanes = (intervals, previous = null) => {
  const lanes = [];
  const of = {};
  const fits = (lane, { start, end }) => (lanes[lane] ?? []).every(other => end <= other.start + SAME_TIME || start >= other.end - SAME_TIME);
  const place = (interval, lane) => {
    (lanes[lane] ??= []).push(interval);
    of[interval.id] = lane;
  };
  // a region just made gets another id once it's saved: it's the one that was at these times
  const ids = new Set(intervals.map(({ id }) => String(id)));
  const gone = Object.keys(previous?.of ?? {}).filter(id => !ids.has(id));
  const before = new Map(intervals.filter(isTimed).map(interval => [interval.id,
    previous?.of[interval.id] !== undefined ? interval.id : gone.find(id => sameInterval(previous.times[id], interval))]));
  const lane_before = interval => previous?.of[before.get(interval.id)];
  const unchanged = interval => lane_before(interval) !== undefined && sameInterval(previous.times[before.get(interval.id)], interval);
  const ordered = intervals.filter(isTimed).sort(byTime);
  for (const interval of ordered) if (unchanged(interval) && fits(lane_before(interval), interval)) place(interval, lane_before(interval));
  for (const interval of ordered) {
    if (of[interval.id] !== undefined) continue;
    let lane = lane_before(interval);
    if (lane === undefined || !fits(lane, interval)) for (lane = 0; !fits(lane, interval); lane++);
    place(interval, lane);
  }
  // without the lanes that are empty now
  const used = Object.keys(lanes).map(Number).filter(lane => lanes[lane]?.length > 0).sort((a, b) => a - b);
  const times = {};
  for (const interval of ordered) {
    of[interval.id] = used.indexOf(of[interval.id]);
    times[interval.id] = { start: interval.start, end: interval.end };
  }
  return { of, count: used.length, times };
};

// Where an interval is drawn, in pixels, or null out of the window: { left, width, start_cut, end_cut } (cut: it goes on
// outside of the window). At least `min` wide, around its middle: a click of 10 ms in an hour shows
export const barBox = ({ start, end }, shown, width, min = 4) => {
  if (end <= shown.start || start >= shown.end) return null;
  const scale = width / (shown.end - shown.start);
  const from = Math.max(0, (start - shown.start) * scale);
  const to = Math.min(width, (end - shown.start) * scale);
  const size = Math.max(min, to - from);
  const left = clamp(size > to - from ? (from + to - size) / 2 : from, 0, width - size);
  return { left, width: size, start_cut: start < shown.start, end_cut: end > shown.end };
};

// How fast the window follows a drag near its ends, in windows per second: the further out, the faster
export const edgeSpeed = (x, left, right, margin = 24) => {
  const by = x < left + margin ? x - (left + margin) : x > right - margin ? x - (right - margin) : 0;
  return clamp(by / margin * 0.4, -1.5, 1.5);
};

// The window moved as little as possible to see an interval, some of the window around: as wide as before when it's enough
export const windowWith = (interval, shown, duration, room = 0.08) => {
  const span = shown.end - shown.start;
  if (interval.start >= shown.start && interval.end <= shown.end) return shown;
  if (interval.end - interval.start > span * (1 - 2 * room)) return windowAround(interval, duration, room);
  const start = clamp(interval.start < shown.start ? interval.start - room * span : interval.end + room * span - span, 0, duration - span);
  return { start, end: start + span };
};

// The part of the file to show to see an interval, with some around
export const windowAround = ({ start, end }, duration, room = 0.5) => {
  const length = end - start;
  const from = Math.max(0, start - room * length), to = Math.min(duration, end + room * length);
  return { start: from, end: to };
};
