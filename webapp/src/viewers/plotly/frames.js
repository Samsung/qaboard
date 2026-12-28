// Plots of values per frame of a video, e.g. the PSNR of each: a click on one shows the frame in the run's videos, and the
// plots mark it (../moment.js). Which axes are frames: those whose title says so, "Frame", "frame number", "Source frame"...
// or what qaboard.yaml says, with `frame_axis: true` (every horizontal axis) or `false` (none).
// Pure functions, on the layouts of figures ready to draw.
import { arrays_by_axis, axis_key, axis_type, is_axis_key, layout_value, subplot_of, title_text } from "./figure";

// not "Number of frames" nor "Frame time (ms)": those are values
const FRAME_TITLE = /^((source|root|video|input|original|global) )?frames?( ?(number|index|idx|id|no\.?|nb|num|#))?( ?[([].*[)\]])?$/i;
const says_frame = title => FRAME_TITLE.test(title_text(title).replace(/[_\s-]+/g, ' ').trim());

// The horizontal axes that are frames, by their id: a Set of 'x', 'x2'... Subplots that share an axis often name it once,
// under the last one: Plotly says which go together with `matches`
export const frame_axes = ({ data = [], layout = {} }, frame_axis) => {
  if (frame_axis === false) return new Set();
  const ids = [...new Set(data.map(subplot_of).filter(({ kind }) => kind === 'cartesian').map(({ x }) => x))];
  // a frame is a number: not on axes of dates or categories
  const with_numbers = found => {
    if (found.length === 0) return new Set();
    const arrays = arrays_by_axis(data);
    return new Set(found.filter(id => !['date', 'category', 'multicategory'].includes(axis_type(layout, axis_key(id), arrays[axis_key(id)] ?? []))));
  };
  if (frame_axis === true) return with_numbers(ids);
  const group_of = id => {
    const seen = new Set();
    let at = id;
    while (layout[axis_key(at)]?.matches && !seen.has(at)) {
      seen.add(at);
      at = layout[axis_key(at)].matches;
    }
    return at;
  };
  const named = Object.keys(layout).filter(key => is_axis_key(key) && key.startsWith('x') && says_frame(layout[key]?.title)).map(key => key.replace('axis', ''));
  if (says_frame(layout_value(layout, 'xaxis')?.title)) named.push('x');
  const groups = new Set(named.map(group_of));
  return with_numbers(ids.filter(id => groups.has(group_of(id))));
};

// The frame of a click on a plot (Plotly's event), if it's on one of these axes
export const clicked_frame = (event, axes) => {
  for (const { x, fullData } of event?.points ?? []) {
    const { kind, x: axis } = subplot_of(fullData ?? {});
    const frame = typeof x === 'string' && x.trim() !== '' ? Number(x) : x;
    if (kind === 'cartesian' && axes.has(axis) && typeof frame === 'number' && Number.isFinite(frame)) return frame;
  }
  return undefined;
};

// The layout, with a line at this frame in each subplot
export const mark_frame = ({ data = [], layout }, axes, frame, color) => {
  if (frame === undefined) return layout;
  const subplots = new Map(data.map(subplot_of)
    .filter(({ kind, x, y }) => kind === 'cartesian' && axes.has(x) && !layout[axis_key(y)]?.overlaying)
    .map(subplot => [subplot.id, subplot]));
  const lines = [...subplots.values()].map(({ x, y }) => ({
    type: 'line', xref: x, yref: `${y} domain`, x0: frame, x1: frame, y0: 0, y1: 1, line: { color, width: 1.5 },
  }));
  return lines.length === 0 ? layout : { ...layout, shapes: [...(Array.isArray(layout.shapes) ? layout.shapes : []), ...lines] };
};
