// Plotly figures that zoom and pan together: in a run's card, the new run's figure and its reference's, and, unless
// users turn it off, the figures of the same file in the other cards (like the image viewers, image-viewer/sync.js).
//
// A view is what users changed on a figure's axes, by axis:
//   { xaxis: { type: 'linear', range: [0, 10] }, yaxis: { type: 'log', autorange: true },
//     xaxis2: { type: 'date', reset: true }, scene: { type: 'scene', camera } }
// `reset`: the figure is back where it started (a double-click, the mode bar's reset): the others go back where *they*
// started, which may not be the same ranges. Figures follow only the axes they share with the one users moved: same
// id and same type (a log axis' range is in decades, a date axis' in dates, a category axis' in positions...).
//
// The figure users move publishes its view; the others relayout as if users had (Plotly's GUI edits: they survive
// redraws, see uirevision). Their own relayout events are ignored while they follow, and what they already show is
// skipped: no feedback loops. Figures off-screen don't follow right away: they catch up when they show.

import { resetAfterEachTest } from "../testState";

const cartesian = /^([xy]axis\d*)\.(range(\[[01]\])?|autorange)$/;
const scene = /^(scene\d*)\.camera$/;

const same_value = (a, b) => {
  if (a === b) return true;
  if (typeof a === 'number' && typeof b === 'number')
    return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
  return false;
};
const same_range = (a, b) => Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => same_value(v, b[i]));
// cameras are small objects of numbers: { eye: {x, y, z}, up, center, projection: {type} }
const same_camera = (a, b) => {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return same_value(a, b);
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  return [...keys].every(key => same_camera(a[key], b[key]));
};

// Where an axis starts, like Plotly's double-click: its own range when the figure sets one, else autorange.
// axis.initial: { range: [start or undefined, end or undefined], autorange } (Plotly's _rangeInitial0/1 and _autorangeInitial)
const is_initial_auto = axis => axis.initial?.range?.[0] === undefined && axis.initial?.range?.[1] === undefined;
const at_start = axis => {
  if (is_initial_auto(axis)) return axis.autorange === true;
  const { range: [start, end], autorange } = axis.initial;
  if (start !== undefined && end !== undefined) return !axis.autorange && same_range(axis.range, [start, end]);
  return axis.autorange === autorange && (start === undefined || same_value(axis.range?.[0], start)) && (end === undefined || same_value(axis.range?.[1], end));
};
const start_attributes = (name, axis) => {
  if (is_initial_auto(axis)) return { [`${name}.autorange`]: true };
  const { range: [start, end], autorange } = axis.initial;
  if (start !== undefined && end !== undefined) return { [`${name}.range`]: [start, end] };
  return { [`${name}.autorange`]: autorange, [`${name}.range`]: [start ?? null, end ?? null] };
};


// A figure's axes, from Plotly's graph div: { xaxis: { type, range, autorange, fixedrange, initial }, scene: { type: 'scene', camera } }
export const axesOf = gd => {
  const full = gd?._fullLayout ?? {};
  const axes = {};
  for (const [name, axis] of Object.entries(full)) {
    if (!axis || typeof axis !== 'object') continue;
    if (/^[xy]axis\d*$/.test(name))
      axes[name] = {
        type: axis.type,
        range: Array.isArray(axis.range) ? [...axis.range] : axis.range,
        autorange: axis.autorange,
        fixedrange: !!axis.fixedrange,
        initial: { range: [axis._rangeInitial0, axis._rangeInitial1], autorange: axis._autorangeInitial },
      };
    else if (/^scene\d*$/.test(name))
      axes[name] = { type: 'scene', camera: axis.camera };
  }
  return axes;
};


// The view of the axes a relayout event changed, given the figure's axes after the change.
// Other changes (the size, the drag mode, maps...) aren't followed.
export const viewChanged = (event, axes) => {
  const view = {};
  for (const key of Object.keys(event ?? {})) {
    const match = key.match(cartesian) ?? key.match(scene);
    const name = match?.[1];
    const axis = axes[name];
    if (!axis || view[name]) continue;
    if (axis.type === 'scene')
      view[name] = { type: 'scene', camera: axis.camera };
    else if (at_start(axis))
      view[name] = { type: axis.type, reset: true };
    else if (axis.autorange && axis.autorange !== false)
      view[name] = { type: axis.type, autorange: axis.autorange };
    else if (Array.isArray(axis.range))
      view[name] = { type: axis.type, range: [...axis.range] };
  }
  return view;
};


// What to relayout for a figure to show a view: only the axes it has, of the same type, that users can move, and
// that don't show it already (so that figures that follow don't answer). null when there's nothing to do.
export const relayoutFor = (view, axes) => {
  const update = {};
  for (const [name, wanted] of Object.entries(view ?? {})) {
    const axis = axes[name];
    if (!axis || !wanted || axis.type !== wanted.type || axis.fixedrange) continue;
    if (wanted.type === 'scene') {
      if (wanted.camera && !same_camera(axis.camera, wanted.camera)) update[`${name}.camera`] = wanted.camera;
    } else if (wanted.reset) {
      if (!at_start(axis)) Object.assign(update, start_attributes(name, axis));
    } else if (wanted.autorange) {
      if (axis.autorange !== wanted.autorange) update[`${name}.autorange`] = wanted.autorange;
    } else if (Array.isArray(wanted.range)) {
      if (axis.autorange || !same_range(axis.range, wanted.range)) update[`${name}.range`] = [...wanted.range];
    }
  }
  return Object.keys(update).length ? update : null;
};


// Groups of figures, by key. The group remembers its view, axis by axis, for figures that show up later.
const groups = new Map();
resetAfterEachTest(() => groups.clear());

// member: { follow(view) }
export const joinPlotGroup = (key, member) => {
  let group = groups.get(key);
  if (!group) {
    group = { members: new Set(), view: {} };
    groups.set(key, group);
  }
  group.members.add(member);
  let left = false;
  return {
    view: () => group.view,
    publish: view => {
      if (left || !view || Object.keys(view).length === 0) return;
      group.view = { ...group.view, ...view };
      for (const other of group.members)
        if (other !== member) other.follow(view);
    },
    leave: () => {
      if (left) return;
      left = true;
      group.members.delete(member);
      if (group.members.size === 0) groups.delete(key);
    },
  };
};

const merge = (a, b) => ({ ...a, ...b });

const observeVisibility = (element, callback) => {
  if (typeof IntersectionObserver === 'undefined') return () => {};
  const observer = new IntersectionObserver(entries => callback(entries.some(entry => entry.isIntersecting)));
  observer.observe(element);
  return () => observer.disconnect();
};


// One figure of a group. Tell it about its graph div's life: `drawn(gd, key)` after Plotly draws it (first or again),
// `relayouted(event)` on its plotly_relayout events, `detach()` when it goes away.
// relayout(gd, update): a Plotly relayout done as if users had made it, that returns a promise.
export const createPlotMember = ({ relayout, observe = observeVisibility }) => {
  let gd = null;
  let key = null;
  let membership = null;
  let revision;
  let visible = true;
  let pending = null;
  let following = 0;
  let unobserve = () => {};

  const apply = view => {
    if (!gd) return;
    const update = relayoutFor(view, axesOf(gd));
    if (!update) return;
    following += 1;
    Promise.resolve(relayout(gd, update)).catch(() => {}).finally(() => { following -= 1; });
  };
  const member = {
    follow: view => {
      if (visible) apply(view);
      else pending = merge(pending, view);
    },
  };

  return {
    drawn: (graph_div, group_key) => {
      if (graph_div !== gd) {
        unobserve();
        gd = graph_div;
        visible = true;
        unobserve = observe(gd, is_visible => {
          visible = is_visible;
          if (visible && pending) {
            const view = pending;
            pending = null;
            apply(view);
          }
        });
      }
      if (group_key !== key) {
        membership?.leave();
        key = group_key;
        membership = key === null || key === undefined ? null : joinPlotGroup(key, member);
        revision = undefined;
      }
      // a new figure (or the first): it shows the group's view
      const figure_revision = gd?.layout?.uirevision;
      if (figure_revision !== revision) {
        revision = figure_revision;
        if (membership) member.follow(membership.view());
      }
    },
    relayouted: event => {
      if (!gd || !membership || following > 0) return;
      membership.publish(viewChanged(event, axesOf(gd)));
    },
    detach: () => {
      unobserve();
      unobserve = () => {};
      membership?.leave();
      membership = null;
      key = null;
      gd = null;
      pending = null;
    },
  };
};
