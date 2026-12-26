// What happened during a run, e.g. a robot's collisions or its planner's errors: a line of JSON per event, in events.jsonl
// or <name>.events.jsonl. This module reads such files and says which events are new, gone or in both runs; it has no React.
// Read the same way in Python (qaboard/events.py), tested on the same files (tests/fixtures/events/). Format:
// docs/design/recordings.md.

// how bad, the worst first
export const SEVERITIES = ['error', 'warning', 'info'];

const is_number = value => typeof value === 'number' && Number.isFinite(value);
const is_text = value => typeof value === 'string' && value.trim() !== '';

// A line's event, or null: only the fields we know, those of the wrong type left out
const parse_line = line => {
  let data;
  try {
    data = JSON.parse(line);
  } catch {
    return null;
  }
  if (data === null || typeof data !== 'object' || !is_number(data.time) || !is_text(data.name)) return null;
  const severity = typeof data.severity === 'string' ? data.severity.toLowerCase() : 'info';
  const event = { time: data.time, name: data.name, severity: SEVERITIES.includes(severity) ? severity : 'info' };
  if (is_text(data.text)) event.text = data.text;
  if (is_number(data.duration) && data.duration > 0) event.duration = data.duration;
  if (Number.isInteger(data.count) && data.count > 1) event.count = data.count;
  return event;
};

const lines_of = text => text.replace(/^\uFEFF/, '').split('\n').filter(line => line.trim() !== '');

// The file's events, by time. null: none of its lines is an event, it's another kind of file that has this name. An
// empty file is a run without events.
export const parse_events = text => {
  const lines = lines_of(text);
  const events = lines.map(parse_line).filter(Boolean);
  if (events.length === 0 && lines.length > 0) return null;
  return events.sort((a, b) => a.time - b.time);
};
// The same, without reading the whole file
export const is_events_file = text => {
  const lines = lines_of(text);
  return lines.length === 0 || lines.some(line => parse_line(line) !== null);
};

// The smallest first: [distance, left, right], then the leftmost
const before = (a, b) => a[0] < b[0] || (a[0] === b[0] && a[1] < b[1]);
const push = (heap, item) => {
  let i = heap.push(item) - 1;
  while (i > 0) {
    const parent = (i - 1) >> 1;
    if (!before(item, heap[parent])) break;
    heap[i] = heap[parent];
    i = parent;
  }
  heap[i] = item;
};
const pop = heap => {
  const [top] = heap;
  const item = heap.pop();
  if (heap.length === 0) return top;
  let i = 0;
  for (;;) {
    let child = 2 * i + 1;
    if (child + 1 < heap.length && before(heap[child + 1], heap[child])) child += 1;
    if (child >= heap.length || !before(heap[child], item)) break;
    heap[i] = heap[child];
    i = child;
  }
  heap[i] = item;
  return top;
};

// Pairs events closest in time first, until a side has none left. Sorted by time, the closest two are always next to each
// other: we look at neighbours only, and stay fast with thousands of them.
const pair_closest = (events_new, events_ref) => {
  const nodes = [...events_new.map(event => ({ event, is_new: true })), ...events_ref.map(event => ({ event, is_new: false }))]
    .sort((a, b) => a.event.time - b.event.time);  // stable: at the same time, the new run's first
  const previous = nodes.map((_, i) => i - 1);
  const next = nodes.map((_, i) => i + 1);
  const heap = [];
  const add = (left, right) => {
    if (left >= 0 && right < nodes.length && nodes[left].is_new !== nodes[right].is_new)
      push(heap, [nodes[right].event.time - nodes[left].event.time, left, right]);
  };
  for (let i = 1; i < nodes.length; i++) add(i - 1, i);
  const pairs = [];
  while (heap.length > 0) {
    const [, left, right] = pop(heap);
    if (nodes[left].paired || nodes[right].paired) continue;
    nodes[left].paired = nodes[right].paired = true;
    pairs.push(nodes[left].is_new ? [nodes[left].event, nodes[right].event] : [nodes[right].event, nodes[left].event]);
    const [l, r] = [previous[left], next[right]];
    if (l >= 0) next[l] = r;
    if (r < nodes.length) previous[r] = l;
    add(l, r);
  }
  const left_over = is_new => nodes.filter(node => !node.paired && node.is_new === is_new).map(node => node.event);
  return { new: left_over(true), gone: left_over(false), pairs };
};

export const kind_of = ({ severity, name }) => `${severity}\0${name}`;
export const group_by = (items, key_of) => {
  const groups = new Map();
  for (const item of items) {
    const key = key_of(item);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  return groups;
};

// What an event says without its numbers, 3 or 3.2: which error it is
export const words_of = ({ text = '' }) => text.replace(/[0-9]+(\.[0-9]+)*/g, '0');
// Whether a pair is another error than the reference's: a collision with a person, not with a pallet. Their numbers can
// differ. A text only one has is a change. Warnings and infos never are.
export const is_changed = (event, was) => event.severity === 'error' && words_of(event) !== words_of(was);

// Pairs events [new, reference] by groups of the same key: { new, gone, pairs }
const pair_by = (key_of, pair, events_new, events_ref) => {
  const [groups_new, groups_ref] = [group_by(events_new, key_of), group_by(events_ref, key_of)];
  const compared = { new: [], gone: [], pairs: [] };
  for (const key of new Set([...groups_new.keys(), ...groups_ref.keys()])) {
    const found = pair(groups_new.get(key) ?? [], groups_ref.get(key) ?? []);
    for (const side of Object.keys(compared)) for (const item of found[side]) compared[side].push(item);
  }
  return compared;
};
// Those that say the same first, then what is left
const pair_same_kind = (events_new, events_ref) => {
  const same = pair_by(words_of, pair_closest, events_new, events_ref);
  const others = pair_closest(same.new, same.gone);
  return { ...others, pairs: [...same.pairs, ...others.pairs] };
};

// { new, gone, pairs: [[new, reference]] }, each by time. Events of the same name and severity are paired: first those with
// the same text, numbers aside, then the others, the closest in time first. No limit on how far apart: a slower run
// doesn't make everything new. A pair can be another error: is_changed.
export const compare_events = (events_new, events_ref) => {
  const compared = pair_by(kind_of, pair_same_kind, events_new, events_ref);
  compared.new.sort((a, b) => a.time - b.time);
  compared.gone.sort((a, b) => a.time - b.time);
  compared.pairs.sort(([a], [b]) => a.time - b.time);
  return compared;
};

// What the list shows: a row per event, { event, change?: 'new' | 'gone' | 'changed', was?: the reference's }. Events that repeat are
// one row, that opens on its `rows`: a planner that fails a hundred times doesn't hide the collision.
const MAX_REPEATS = 3;
export const with_repeats_folded = rows => {
  const groups = group_by(rows, ({ event, change }) => `${change}\0${kind_of(event)}`);
  return [...groups.values()]
    .flatMap(same => same.length > MAX_REPEATS ? [{ event: same[0].event, change: same[0].change, rows: same }] : same)
    .sort((a, b) => a.event.time - b.event.time);
};

// "00:12.4", "1:02:12.4" when with_hours: all the times of a list are written the same way, their digits align
export const HOUR = 3600;
export const format_time = (seconds, with_hours = Math.abs(seconds) >= HOUR) => {
  const tenths = Math.round(Math.abs(seconds) * 10);
  const [hours, minutes] = [Math.floor(tenths / 36000), Math.floor(tenths / 600)];
  const pad = value => String(value).padStart(2, '0');
  const rest = `${pad(Math.floor(tenths / 10) % 60)}.${tenths % 10}`;
  return `${seconds < 0 && tenths > 0 ? '−' : ''}${with_hours ? `${hours}:${pad(minutes % 60)}` : pad(minutes)}:${rest}`;
};
// "3.2 s", "2 min 5 s"
export const format_duration = seconds => {
  if (seconds < 0.095) return `${Math.max(1, Math.round(seconds * 1000))} ms`;
  if (seconds < 59.95) return `${seconds.toFixed(1)} s`;
  return `${Math.floor(Math.round(seconds) / 60)} min ${Math.round(seconds) % 60} s`;
};
