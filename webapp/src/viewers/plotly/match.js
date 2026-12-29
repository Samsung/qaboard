// What is the same thing in two figures: which subplot of a reference's figure is which of the new one's, and which
// trace is which. By their names first: a figure that got another subplot or another curve moves the next ones.
import { axis_key, subplot_of, title_text, type_of } from './figure';

// Names often say a result: "person (AP50 0.19)", "SLO 12 ms". The same thing has the same words, whatever its numbers
export const without_numbers = name => String(name ?? '').replace(/[-+]?\d+([.,]\d+)*(e[-+]?\d+)?/gi, '#').replace(/\s+/g, ' ').trim();
const name_of = trace => title_text(trace.name);

const domain_of = (layout, id, seen = 0) => {
  const axis = layout?.[axis_key(id)] ?? {};
  // an axis over another one takes its room
  if (axis.overlaying && axis.overlaying !== 'free' && seen < 3) return domain_of(layout, axis.overlaying, seen + 1);
  return axis.domain ?? [0, 1];
};

// The cells of a figure's grid: [{ title, subplots: [{ id, x, y }] }]. A cell has several subplots when axes are drawn over
// others (yaxis2). Subplots' titles are annotations, centered above them (Plotly.py's subplot_titles, Plotly Express' facets).
const cells_of = ({ traces, layout }) => {
  const cells = new Map();
  for (const trace of traces) {
    const { id, kind, x, y } = subplot_of(trace);
    if (kind !== 'cartesian') continue;
    const [dx, dy] = [domain_of(layout, x), domain_of(layout, y)];
    const key = [...dx, ...dy].map(v => Number(v).toFixed(3)).join(' ');
    if (!cells.has(key)) cells.set(key, { dx, dy, subplots: [] });
    const cell = cells.get(key);
    if (!cell.subplots.some(subplot => subplot.id === id)) cell.subplots.push({ id, x, y });
  }
  const annotations = (Array.isArray(layout?.annotations) ? layout.annotations : []).filter(a => a?.xref === 'paper' && a?.yref === 'paper' && a.showarrow === false);
  return [...cells.values()].map(cell => {
    const title = annotations.find(({ x, y }) => Math.abs(x - (cell.dx[0] + cell.dx[1]) / 2) < 0.02 && y >= cell.dy[1] - 0.01 && y <= cell.dy[1] + 0.06);
    return { ...cell, title: title_text(title?.text) };
  });
};

// The subplot of the new figure for each of another figure's: Map(id -> { id, x, y }), without those the new figure
// doesn't have. By their titles when they all have one, else by their axes.
export const match_subplots = (figure, other) => {
  const [cells, other_cells] = [cells_of(figure), cells_of(other)];
  const titled = list => {
    const titles = list.map(cell => without_numbers(cell.title));
    return list.length > 1 && titles.every(Boolean) && new Set(titles).size === list.length;
  };
  const matched = new Map();
  if (titled(cells) && titled(other_cells)) {
    for (const cell of other_cells) {
      const same = cells.find(c => without_numbers(c.title) === without_numbers(cell.title));
      cell.subplots.forEach((subplot, i) => same?.subplots[i] && matched.set(subplot.id, same.subplots[i]));
    }
  } else {
    const ids = new Set(cells.flatMap(cell => cell.subplots.map(subplot => subplot.id)));
    for (const { subplots } of other_cells)
      for (const subplot of subplots)
        if (ids.has(subplot.id)) matched.set(subplot.id, subplot);
  }
  // 3D scenes, polar plots, maps...: by their names. They have no room of their own to look for a title above
  const others = new Set(figure.traces.map(subplot_of).filter(s => s.kind !== 'cartesian').map(s => s.id));
  for (const { id, kind } of other.traces.map(subplot_of))
    if (kind !== 'cartesian' && others.has(id)) matched.set(id, { id });
  return matched;
};

// A trace moved to the subplot it matches
export const move_trace = (trace, subplot) => {
  const from = subplot_of(trace);
  if (from.kind !== 'cartesian' || !subplot || subplot.id === from.id) return trace;
  return { ...trace, xaxis: subplot.x, yaxis: subplot.y };
};


// The index in `series` ([{ trace }]) of each trace: the same name in the same subplot, else the same words, else the
// same place among those without a name, else the only ones left. undefined: nothing like it. Each is used once.
export const match_series = (series, traces) => {
  const matched = traces.map(() => undefined);
  const free = new Set(series.keys());
  const place = trace => `${subplot_of(trace).id} ${type_of(trace).replace(/gl$/, '')}`;
  const pass = (key_of, { only_one = false } = {}) => {
    const by_key = new Map();
    for (const index of free) {
      const key = key_of(series[index].trace);
      if (key !== undefined) by_key.set(key, [...(by_key.get(key) ?? []), index]);
    }
    const waiting = new Map();
    traces.forEach((trace, i) => {
      const key = matched[i] === undefined ? key_of(trace) : undefined;
      if (key !== undefined) waiting.set(key, [...(waiting.get(key) ?? []), i]);
    });
    for (const [key, indices] of waiting) {
      const candidates = by_key.get(key) ?? [];
      if (only_one && (candidates.length !== 1 || indices.length !== 1)) continue;
      indices.slice(0, candidates.length).forEach((trace_index, i) => {
        matched[trace_index] = candidates[i];
        free.delete(candidates[i]);
      });
    }
  };
  pass(trace => name_of(trace) ? `${place(trace)} ${name_of(trace)}` : undefined);
  pass(trace => name_of(trace) ? `${place(trace)} ${without_numbers(name_of(trace))}` : undefined);
  pass(trace => name_of(trace) ? undefined : place(trace));
  pass(place, { only_one: true });
  return matched;
};
export const series_name = name_of;
