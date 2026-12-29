// Figures side by side, made comparable at a glance: the same ranges on the axes they share, the same categories at the
// same places, the same values in the same colors, the same curve in the same color. Zooming one zooms the others
// (plotlySync.js), so they must start from the same place.
//
// Axes stay automatic: they're only told to include the values of the other figures. A double-click still resets them.
import { arrays_by_axis, axis_key, axis_type, colorway_of, is_array, is_axis_key, layout_value, position_axis, subplot_of, type_of, values } from './figure';
import { bin_values, share_bins, with_bins } from './bins';
import { match_series, match_subplots, move_trace } from './match';
import { drawn_figure, family_of } from './compare';
import { order_categories, union_range } from './merge';
import { is_color } from './styles';

const extend = (extent, array) => {
  for (const value of values(array)) {
    if (is_array(value)) extend(extent, value);
    else {
      const number = typeof value === 'number' ? value : value === null || value === undefined || value === '' ? NaN : Number(value);
      if (!Number.isFinite(number)) continue;
      if (number < extent[0]) extent[0] = number;
      if (number > extent[1]) extent[1] = number;
    }
  }
  return extent;
};
const extent_of = (...arrays) => arrays.reduce(extend, [Infinity, -Infinity]);
const is_extent = extent => extent[0] <= extent[1];
const union = extents => extents.reduce(([a, b], [c, d]) => [Math.min(a, c), Math.max(b, d)], [Infinity, -Infinity]);


// How far a violin goes past its values: twice the bandwidth Plotly smooths them with
const violin_margin = trace_values => {
  const sorted = values(trace_values).filter(Number.isFinite).toSorted((a, b) => a - b);
  if (sorted.length < 2) return 0;
  const mean = sorted.reduce((sum, v) => sum + v, 0) / sorted.length;
  const deviation = Math.sqrt(sorted.reduce((sum, v) => sum + (v - mean) ** 2, 0) / (sorted.length - 1));
  const quartiles = sorted[Math.floor(sorted.length * 0.75)] - sorted[Math.floor(sorted.length * 0.25)];
  return 2 * 1.059 * Math.min(deviation, quartiles / 1.349) * sorted.length ** -0.2;
};
// The ends of stacks: bars at the same position, or areas of the same group, on top of each other
const stacks_extent = (traces, positions, heights) => {
  const stacks = new Map();
  for (const trace of traces) {
    const at = values(trace[positions]);
    values(trace[heights]).forEach((value, i) => {
      if (!Number.isFinite(value)) return;
      const key = `${trace.stackgroup ?? ''} ${trace.offsetgroup ?? ''} ${at[i] ?? i} ${value < 0 && !trace.stackgroup}`;
      stacks.set(key, (stacks.get(key) ?? 0) + value);
    });
  }
  return extent_of([...stacks.values(), 0]);
};

// The lowest and highest values of the figure along an axis, or null when only Plotly knows
const value_types = new Set(['scatter', 'scattergl', 'bar', 'box', 'violin']);
const cell_types = new Set(['heatmap', 'contour']);
const axis_extent = (figure, key) => {
  let all = [Infinity, -Infinity];
  let from_zero = false;
  const stacked = [];
  for (const trace of figure.traces) {
    const { kind, x, y } = subplot_of(trace);
    if (kind !== 'cartesian') continue;
    for (const [dimension, id] of [['x', x], ['y', y]]) {
      if (axis_key(id) !== key) continue;
      const type = type_of(trace);
      const array = trace[dimension];
      if (cell_types.has(type)) {
        // without positions, cells are numbered
        const rows = values(trace.z);
        const count = dimension === 'y' ? rows.length : values(rows[0]).length;
        all = union([all, is_array(array) ? extent_of(array) : [0, Math.max(0, count - 1)]]);
      } else if (type === 'histogram' && trace[`${position_axis(trace)}bins`]?.size !== undefined && trace[`autobin${position_axis(trace)}`] === false) {
        // binned by us
        const bins = { dimension: position_axis(trace), ...trace[`${position_axis(trace)}bins`] };
        if (dimension !== bins.dimension) from_zero = true;
        all = union([all, dimension === bins.dimension ? [bins.start, bins.end] : extent_of(bin_values(trace, bins).heights, [0])]);
      } else if (!value_types.has(type)) return null;
      else if (trace.stackgroup && dimension === (trace.orientation === 'h' ? 'x' : 'y')) {
        if (trace.groupnorm) return null;
        stacked.push([trace, dimension]);
      } else if (type === 'bar' && dimension !== position_axis(trace)) {
        if (trace.base !== undefined) return null;
        from_zero = true;
        if (['stack', 'relative'].includes(layout_value(figure.layout, 'barmode'))) stacked.push([trace, dimension]);
        else all = union([all, extent_of(array, [0])]);
      } else if (is_array(array)) {
        const extent = extent_of(array);
        const margin = type === 'violin' && dimension !== position_axis(trace) && trace.spanmode !== 'hard' ? violin_margin(array) : 0;
        all = union([all, [extent[0] - margin, extent[1] + margin]]);
      }
    }
  }
  if (stacked.length > 0) {
    from_zero = true;
    const [, dimension] = stacked[0];
    all = union([all, stacks_extent(stacked.map(([trace]) => trace), dimension === 'y' ? 'x' : 'y', dimension)]);
  }
  return is_extent(all) ? { extent: all, from_zero } : null;
};

const pad = ([low, high], { is_log, from_zero, tight }) => {
  if (tight) return [low, high];
  if (is_log) {
    if (!(low > 0)) return [high, high];
    const margin = Math.log10(high / low) * 0.05;
    return [low * 10 ** -margin, high * 10 ** margin];
  }
  const margin = (high - low) * 0.05;
  return [from_zero && low >= 0 ? low : low - margin, from_zero && high <= 0 ? high : high + margin];
};

const is_counts = (figure, key) => figure.traces.some(trace => type_of(trace) === 'histogram' && axis_key(subplot_of(trace)[position_axis(trace) === 'x' ? 'y' : 'x']) === key);

// Dates as Plotly reads them, without a time zone: "2026-01-31 12:00"
const to_ms = value => {
  const [, date, time] = String(value).trim().match(/^(\d{4}-\d\d-\d\d)(?:[ T](\d\d:\d\d(?::\d\d(?:\.\d+)?)?))?/) ?? [];
  return date ? Date.parse(`${date}T${time ?? '00:00'}Z`) : NaN;
};
const from_ms = ms => new Date(ms).toISOString().replace('T', ' ').replace('Z', '');
const align_dates = (axes, arrays, members) => {
  // bars and boxes are wider than their date: Plotly knows by how much
  if (members.some(({ figure }) => figure.traces.some(trace => family_of(trace) !== 'line'))) return axes;
  let extent = [Infinity, -Infinity];
  for (const list of arrays) for (const array of list) for (const value of values(array)) {
    const ms = to_ms(value);
    if (Number.isFinite(ms)) extent = [Math.min(extent[0], ms), Math.max(extent[1], ms)];
  }
  if (!is_extent(extent)) return axes;
  return axes.map(axis => ({ ...axis, autorangeoptions: { include: extent.map(from_ms), ...axis.autorangeoptions } }));
};

// members: [{ figure, key }], the same axis in each figure. => their axes, in the same order
const align_axis = members => {
  const axes = members.map(({ figure, key }) => figure.layout[key] ?? {});
  const arrays = members.map(({ figure, key }) => arrays_by_axis(figure.traces)[key] ?? []);
  // the counts of histograms aren't in the figure
  const types = new Set(members.map(({ figure, key }, i) => axis_type(figure.layout, key, arrays[i]) ?? (is_counts(figure, key) ? 'linear' : undefined)).filter(Boolean));
  if (types.size !== 1) return axes;
  const [type] = types;
  if (type === 'category') {
    const [{ figure, key }] = members;
    const { categoryarray } = order_categories(figure.layout, key, arrays.flat());
    if (!categoryarray || axes.some(axis => axis.categoryorder || axis.categoryarray)) return axes;
    const same = arrays.every(list => new Set(list.flatMap(array => [...values(array)])).size === categoryarray.length);
    const range = [-0.5, categoryarray.length - 0.5];
    return axes.map(axis => ({
      ...axis,
      categoryorder: 'array',
      categoryarray,
      // room for the categories only the others have
      ...(same || axis.range ? {} : { range: axis.autorange === 'reversed' ? range.toReversed() : range, autorange: false }),
    }));
  }
  const with_range = axes.filter(axis => Array.isArray(axis.range));
  if (with_range.length === axes.length) {
    const range = union_range(axes.map(axis => axis.range));
    return axes.map(axis => ({ ...axis, range }));
  }
  if (with_range.length > 0) return axes;
  if (type === 'date') return align_dates(axes, arrays, members);
  if (!['linear', 'log'].includes(type)) return axes;
  const extents = members.map(({ figure, key }) => axis_extent(figure, key));
  if (extents.some(extent => !extent)) return axes;
  const lines_only = members.every(({ figure }) => figure.traces.every(trace => family_of(trace) === 'line' ? trace.mode === 'lines' : cell_types.has(type_of(trace)) || type_of(trace) === 'histogram'));
  const from_zero = extents.some(extent => extent.from_zero) || axes.some(axis => ['tozero', 'nonnegative'].includes(axis.rangemode));
  const include = pad(union(extents.map(({ extent }) => extent)), { is_log: type === 'log', from_zero, tight: members[0].key.startsWith('x') && lines_only });
  return axes.map(axis => ({ ...axis, autorangeoptions: { include, ...axis.autorangeoptions } }));
};

// The axes of radars and of 3D scenes: { polar: { radialaxis: 'r' } }: the subplot's axes, and the traces' values along them
const OTHER_AXES = { polar: { radialaxis: 'r' }, scene: { xaxis: 'x', yaxis: 'y', zaxis: 'z' } };
const align_others = (drawn, layouts) => {
  const subplots = new Map();
  drawn.forEach(({ traces }, f) => {
    for (const trace of traces) {
      const { id, kind } = subplot_of(trace);
      if (!OTHER_AXES[kind]) continue;
      if (!subplots.has(id)) subplots.set(id, { kind, traces: drawn.map(() => []) });
      subplots.get(id).traces[f].push(trace);
    }
  });
  for (const [id, { kind, traces }] of subplots) {
    if (traces.some(list => list.length === 0)) continue;
    for (const [name, attribute] of Object.entries(OTHER_AXES[kind])) {
      const axes = layouts.map(layout => layout[id]?.[name] ?? {});
      if (axes.some(axis => axis.range || (axis.type && axis.type !== 'linear'))) continue;
      const arrays = traces.flat().map(trace => trace[attribute]);
      if (!arrays.every(is_array) || axis_type({}, name, arrays.map(array => values(array).flat())) !== 'linear') continue;
      const [low, high] = extent_of(...arrays);
      if (!(low <= high)) continue;
      // scenes add 1/32 of the range around it
      const margin = kind === 'scene' ? (high - low) / 32 : 0;
      const include = [low - margin, high + margin];
      layouts.forEach((layout, f) => {
        layouts[f] = { ...layout, [id]: { ...layout[id], [name]: { ...axes[f], autorangeoptions: { include, ...axes[f].autorangeoptions } } } };
      });
    }
  }
};

// Gauges go to 1.5 times their value by default: the largest, for all
const align_gauges = figures => {
  const gauges = figures.map(({ data }) => data.map((trace, index) => ({ trace, index }))
    .filter(({ trace }) => type_of(trace) === 'indicator' && String(trace.mode).includes('gauge')));
  if (gauges.some(list => list.length !== gauges[0].length)) return figures;
  const data = figures.map(figure => [...figure.data]);
  gauges[0].forEach((_, i) => {
    const same = gauges.map(list => list[i]);
    if (same.some(({ trace }) => trace.gauge?.axis?.range || !(trace.value > 0))) return;
    const range = [0, 1.5 * Math.max(...same.map(({ trace }) => trace.value))];
    same.forEach(({ trace, index }, f) => { data[f][index] = { ...trace, gauge: { ...trace.gauge, axis: { ...trace.gauge?.axis, range } } }; });
  });
  return figures.map((figure, f) => ({ ...figure, data: data[f] }));
};

// The axes of a figure that are the first one's: { [its axis]: the first's }. Subplots with titles may have moved
const same_axes = (first, figure) => {
  const subplots = match_subplots(first, figure);
  const axes = {};
  for (const { id, kind, x, y } of figure.traces.map(subplot_of)) {
    if (kind !== 'cartesian' || !subplots.has(id)) continue;
    axes[axis_key(x)] ??= axis_key(subplots.get(id).x);
    axes[axis_key(y)] ??= axis_key(subplots.get(id).y);
  }
  return axes;
};


// The scales of colors: what their attributes are called on the traces, and where their values are
const scale_of = trace => {
  const type = type_of(trace);
  if (['heatmap', 'contour', 'choropleth', 'choroplethmap', 'densitymap'].includes(type)) return { prefix: 'z', of: trace, from: trace.z };
  if (type === 'surface') return { prefix: 'c', of: trace, from: is_array(trace.surfacecolor) ? trace.surfacecolor : trace.z };
  const colors = trace.marker?.color;
  if (is_array(colors) && !values(colors).some(is_color)) return { prefix: 'c', of: trace.marker, from: colors, in_marker: true };
  return null;
};
const align_colors = figures => {
  const layouts = figures.map(({ layout }) => layout);
  const data = figures.map(({ data }) => [...data]);
  // [{ figure, index, scale }], by what shares a scale: a color axis of the layout, else the trace's place in its figure
  const groups = new Map();
  figures.forEach((figure, f) => {
    const nth = {};
    figure.data.forEach((trace, index) => {
      const scale = trace && scale_of(trace);
      if (!scale) return;
      const coloraxis = scale.of.coloraxis;
      const place = `${subplot_of(trace).id} ${type_of(trace)}`;
      nth[place] = (nth[place] ?? -1) + 1;
      const key = coloraxis ?? `${place} ${nth[place]}`;
      groups.set(key, [...(groups.get(key) ?? []), { figure: f, index, scale, coloraxis }]);
    });
  });
  for (const members of groups.values()) {
    if (new Set(members.map(m => m.figure)).size < figures.length) continue;
    const [low, high] = extent_of(...members.map(m => m.scale.from));
    if (!(low < high)) continue;
    for (const { figure, index, scale, coloraxis } of members) {
      const target = coloraxis ? layouts[figure][coloraxis] ?? {} : scale.of;
      const prefix = coloraxis ? 'c' : scale.prefix;
      const [min, max, mid] = [`${prefix}min`, `${prefix}max`, `${prefix}mid`];
      if (target[min] !== undefined || target[max] !== undefined) continue;
      const center = target[mid];
      const reach = Math.max(Math.abs(high - center), Math.abs(low - center));
      const range = typeof center === 'number' ? { [min]: center - reach, [max]: center + reach } : { [min]: low, [max]: high };
      if (coloraxis) layouts[figure] = { ...layouts[figure], [coloraxis]: { ...target, ...range } };
      else if (scale.in_marker) data[figure][index] = { ...data[figure][index], marker: { ...target, ...range } };
      else data[figure][index] = { ...data[figure][index], ...range };
    }
  }
  return figures.map((_, f) => ({ data: data[f], layout: layouts[f] }));
};


// Which curve is which: a number for each trace of each figure, the same for the same curve. Those of the first figure
// are its traces' indices
const match_curves = figures => {
  const series = [];
  const first = { traces: figures[0].data, layout: figures[0].layout };
  return figures.map(({ data, layout }, f) => {
    const subplots = f === 0 ? null : match_subplots(first, { traces: data, layout });
    const traces = data.map(trace => {
      const { id, x, y } = subplot_of(trace);
      return f === 0 ? trace : move_trace(trace, subplots.get(id) ?? { id: `only ${id}`, x: `${x} only`, y: `${y} only` });
    });
    const matched = f === 0 ? [] : match_series(series, traces);
    return traces.map((trace, i) => matched[i] ?? series.push({ trace }) - 1);
  });
};

// Histograms with the same bins
const align_bins = (figures, curves) => {
  const bins = {};
  figures.forEach(({ data }, f) => data.forEach((trace, i) => {
    const curve = curves[f][i];
    if (type_of(trace) !== 'histogram' || curve in bins) return;
    bins[curve] = share_bins(figures.flatMap((figure, g) => figure.data.filter((_, j) => curves[g][j] === curve)));
  }));
  return figures.map((figure, f) => ({ ...figure, data: figure.data.map((trace, i) => bins[curves[f][i]] ? with_bins(trace, bins[curves[f][i]]) : trace) }));
};

// Curves that don't set their color get one by their place: a reference with one more curve would shift them all. One
// the first figure doesn't have gets the next color, that isn't another curve's
const align_curves = (figures, curves) => {
  const colorway = colorway_of(figures[0].layout);
  return figures.map((figure, f) => ({
    ...figure,
    data: figure.data.map((trace, i) => {
      const has_color = [trace.line?.color, trace.marker?.color].some(color => color !== undefined);
      if (has_color || curves[f][i] === i || !['line', 'bar', 'box'].includes(family_of(trace))) return trace;
      const color = colorway[curves[f][i] % colorway.length];
      return { ...trace, marker: { ...trace.marker, color }, ...(family_of(trace) === 'line' ? { line: { ...trace.line, color } } : {}) };
    }),
  }));
};


const automargin = layout => {
  const with_margin = { ...layout };
  for (const key of new Set(['xaxis', 'yaxis', ...Object.keys(layout).filter(is_axis_key)])) with_margin[key] = { automargin: true, ...layout[key] };
  return with_margin;
};

// figures: [{ data, layout }], each with its own layout. => the same ones, aligned: [{ data, layout, axes, curves }]
//    axes: { [its axis]: the first figure's } when its subplots aren't at the same place, else undefined
//    curves: which curve each trace is, the same number in each figure
export const align_figures = figures => {
  const cleaned = figures.map(({ data, layout }) => ({ data: data.filter(trace => trace && typeof trace === 'object'), layout: automargin(layout ?? {}) }));
  if (figures.length < 2) return cleaned;
  const curves = match_curves(cleaned);
  const binned = align_bins(cleaned, curves);
  const drawn = binned.map(drawn_figure);
  const layouts = binned.map(({ layout }) => ({ ...layout }));
  const names = drawn.map(figure => same_axes(drawn[0], figure));
  for (const key of new Set(Object.values(names[0]))) {
    const members = drawn.flatMap((figure, f) => Object.keys(names[f]).filter(own => names[f][own] === key).slice(0, 1).map(own => ({ figure, f, key: own })));
    if (members.length > 1) align_axis(members).forEach((axis, i) => { layouts[members[i].f][members[i].key] = axis; });
  }
  align_others(drawn, layouts);
  const aligned = align_colors(align_gauges(align_curves(binned.map(({ data }, i) => ({ data, layout: layouts[i] })), curves)));
  return aligned.map((figure, f) => ({ ...figure, curves: curves[f], axes: Object.entries(names[f]).some(([own, name]) => own !== name) ? names[f] : undefined }));
};
