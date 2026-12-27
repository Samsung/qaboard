// The figures of several results on the same axes: the new run's, with the references' (and the ground truth's).
//
// - What is the same curve in each figure is found by its name and subplot (match.js). It keeps one color, one legend
//   entry, and one switch: a click on the legend hides it for all the results.
// - Whose it is: the new run's are drawn as the figure says, the references' dashed and washed out, a dash per
//   reference (styles.js). With a single curve per subplot, colors have nothing else to say: they are the results' own
//   colors, those of the page. A color the figure picks always stays, but with several references, which couldn't be
//   told apart: then theirs are the page's.
// - Bars, boxes and violins are drawn next to each other; stacks are stacked apart; histograms are outlined; a table and
//   a number say what changed.
// - A curve that is exactly the same (an SLO, a model's curve that didn't move) is drawn once, and `sides` say so.
import { arrays_by_axis, axis_key, axis_type, colorway_of, is_array, is_axis_key, layout_value, position_axis, same_data, subplot_of, top_margin, type_of, values } from './figure';
import { match_series, match_subplots, move_trace, series_name } from './match';
import { bar_mode, drawn_figure, family_of, nth_of_type, same_rows, type_name, unshareable } from './compare';
import { bin_values, share_bins, with_bins } from './bins';
import { DASHES, EXTRA_COLORS, SYMBOLS, is_color, is_dark_color, is_opaque, open_symbol, similar, wash, with_alpha } from './styles';

// how much the references' curves are washed out: more when only that and their dash tell them from the new ones
const WASH = 0.38;
const WASH_OWN_COLOR = 0.15;
const TRANSPARENT = 'rgba(0,0,0,0)';
// bars at this many numbers or dates are a histogram: the references' are drawn as its outline
const MIN_BINS = 12;

const own_color = trace => [trace.line?.color, trace.marker?.color, trace.fillcolor].find(is_color);
// one color per bar or per point: they mean something
const has_colors = trace => is_array(trace.marker?.color) && values(trace.marker.color).some(is_color);
const fills_next = trace => trace.fill === 'tonexty' || trace.fill === 'tonextx' || trace.fill === 'tonext';
const has_lines = trace => (trace.mode === undefined || String(trace.mode).includes('lines')) && trace.line?.width !== 0;
const wash_all = (color, ...args) => Array.isArray(color) ? color.map(c => wash(c, ...args)) : wash(color, ...args);


// The dash of each side but the new one. Those the new figure draws itself come last: they mean something there
const side_dashes = (figure, sides) => {
  const used = new Set(figure.traces.map(trace => trace.line?.dash).filter(Boolean));
  const dashes = [...DASHES.filter(dash => !used.has(dash)), ...DASHES.filter(dash => used.has(dash))];
  return Object.fromEntries(sides.slice(1).map((side, i) => [side.id, dashes[i % dashes.length]]));
};

// What is drawn: [{ trace: the first figure's that has it, traces: { [side id]: trace } }], in the order of the figures
const all_series = (sides, figures) => {
  const series = [];
  const dropped = [];
  sides.forEach((side, s) => {
    const subplots = s === 0 ? null : match_subplots(figures[0], figures[s]);
    const traces = [];
    for (const trace of figures[s].traces) {
      const subplot = subplots?.get(subplot_of(trace).id);
      if (subplots && figures[0].traces.length > 0 && !subplot) dropped.push({ side, trace });
      else traces.push(subplot ? move_trace(trace, subplot) : trace);
    }
    const matched = s === 0 ? traces.map(() => undefined) : match_series(series, traces);
    traces.forEach((trace, i) => {
      if (matched[i] === undefined) series.push({ trace, first: s, traces: { [side.id]: trace } });
      else series[matched[i]].traces[side.id] = trace;
    });
  });
  return { series, dropped };
};

// Each series' color, the one Plotly would give it in its own figure if it doesn't set one
const color_series = (series, figures) => {
  const colorway = colorway_of(figures[0].layout);
  const palette = [...colorway, ...EXTRA_COLORS.filter(color => !colorway.some(c => similar(c, color)))];
  const taken = [];
  series.forEach((item, index) => {
    const own = own_color(item.trace);
    const { id } = subplot_of(item.trace);
    item.own_color = own;
    const is_free = color => !taken.some(t => t.subplot === id && similar(t.color, color));
    // the new figure's colors are its own, even when it uses one twice. A curve only a reference has gets a free one
    item.color = item.first === 0
      ? own ?? palette[index % palette.length]
      : [own, ...palette].find(color => color !== undefined && is_free(color)) ?? own ?? palette[index % palette.length];
    taken.push({ subplot: id, color: item.color });
  });
  return colorway;
};

// One curve per subplot, or none: then colors can say whose they are. Boxes and bars are told apart by their place
const is_single = series => {
  const counts = {};
  for (const { trace } of series) {
    const { id } = subplot_of(trace);
    counts[id] = (counts[id] ?? 0) + 1;
  }
  return Object.values(counts).every(count => count <= 1);
};


// The hover label says whose value it is: Plotly Express' templates end with an empty <extra></extra>
const with_hover = (trace, name) => {
  const hover = { hoverlabel: { namelength: -1, ...trace.hoverlabel } };
  if (typeof trace.hovertemplate === 'string') hover.hovertemplate = trace.hovertemplate.replace(/<extra>\s*<\/extra>/g, `<extra>${name}</extra>`);
  else if (typeof trace.hoverinfo === 'string' && !/name|all|none|skip/.test(trace.hoverinfo)) hover.hoverinfo = `${trace.hoverinfo}+name`;
  return hover;
};

const draw_line = (trace, { side, color, washed, dash, number, recolor, symbols }) => {
  const type = type_of(trace);
  const is_new = number === 0;
  const marker_color = trace.marker?.color;
  const is_scale = is_array(marker_color) && !values(marker_color).some(is_color);
  if (is_new)
    return {
      ...trace,
      line: { ...trace.line, color: recolor ? color : trace.line?.color ?? color },
      marker: { ...trace.marker, color: recolor && !is_array(marker_color) ? color : marker_color ?? color },
    };
  const styled = {
    ...trace,
    line: { ...trace.line, color: washed(color), dash },
    marker: {
      ...trace.marker,
      color: is_scale ? marker_color : is_array(marker_color) ? values(marker_color).map(washed) : washed(!recolor && is_color(marker_color) ? marker_color : color),
      ...(is_scale ? { showscale: false } : {}),
    },
  };
  // the maps' symbols are icons
  if (type !== 'scattermap' && type !== 'scattermapbox')
    styled.marker.symbol = open_symbol((symbols ? undefined : SYMBOLS[(number - 1) % SYMBOLS.length]) ?? trace.marker?.symbol, type === 'scatter3d');
  if (is_scale) styled.opacity = (trace.opacity ?? 1) * 0.5;
  for (const error of ['error_x', 'error_y', 'error_z'])
    if (trace[error]?.color) styled[error] = { ...trace[error], color: washed(trace[error].color) };
  if (trace.stackgroup) {
    // its own stack, as lines over the new one's areas
    styled.stackgroup = `${trace.stackgroup} ${side.id}`;
    styled.fillcolor = TRANSPARENT;
  } else if (fills_next(trace))
    // a band: that's what it shows, so it stays, fainter
    styled.fillcolor = with_alpha(washed(is_color(trace.fillcolor) ? trace.fillcolor : color), 0.15);
  else if (trace.fill && trace.fill !== 'none')
    styled.fill = 'none';
  return styled;
};

const PATTERNS = ['/', '\\', 'x', '-', '.'];
const draw_bar = (trace, { side, color, washed, number, recolor, index, mode, bins, step, dash }) => {
  const own = trace.marker?.color;
  const base = recolor || own === undefined ? color : is_array(own) ? [...values(own)] : own;
  const position = position_axis(trace);
  if (number > 0 && (step || bins)) {
    // the outline of a histogram, over the new one's bars
    const { name, xaxis, yaxis, visible, legendgroup, legendrank, hoverlabel, hovertemplate, hoverinfo } = trace;
    const value = position === 'x' ? 'y' : 'x';
    const { centers, heights } = bins ? bin_values(trace, bins) : { centers: trace[position], heights: trace[value] };
    return {
      ...Object.fromEntries(Object.entries({ name, xaxis, yaxis, visible, legendgroup, legendrank, hoverlabel, hovertemplate, hoverinfo }).filter(([, v]) => v !== undefined)),
      type: 'scatter', mode: 'lines', [position]: centers, [value]: heights,
      line: { color: washed(color), dash, width: 2, shape: position === 'x' ? 'hvh' : 'vhv' },
    };
  }
  const placed = {
    ...(bins ? with_bins(trace, bins) : trace),
    // stacks next to each other, or bars next to each other in each group
    ...(mode === 'overlay' ? {} : {
      offsetgroup: mode === 'group' ? `${trace.offsetgroup ?? index} ${side.id}` : `${trace.offsetgroup ?? ''} ${side.id}`,
      width: undefined,
      offset: undefined,
    }),
  };
  if (number === 0) return { ...placed, marker: { ...trace.marker, color: base } };
  const washed_base = Array.isArray(base) ? base.map(washed) : washed(base);
  const is_scale = is_array(own) && !values(own).some(is_color);
  return {
    ...placed,
    // hatched like lines are dashed
    marker: {
      ...trace.marker,
      color: washed_base,
      line: { width: 1, ...(is_scale ? {} : { color: washed_base }), ...trace.marker?.line },
      pattern: { shape: PATTERNS[(number - 1) % PATTERNS.length], size: 6, solidity: 0.45, ...trace.marker?.pattern },
      ...(is_scale ? { showscale: false } : {}),
    },
  };
};

const draw_box = (trace, { side, color, washed, number, recolor, index, mode, split }) => {
  const placed = { ...trace };
  // without positions, a box is at its name's: the references', named after them too, are at the same one
  const position = position_axis(trace);
  if (trace[position] === undefined && trace[`${position}0`] === undefined && trace.name !== undefined) placed[`${position}0`] = trace.name;
  if (split) placed.side = number === 0 ? 'negative' : 'positive';
  else placed.offsetgroup = mode === 'group' ? `${trace.offsetgroup ?? index} ${side.id}` : side.id;
  const line_color = recolor ? color : [trace.line?.color, trace.marker?.color].find(is_color) ?? color;
  const drawn = number === 0 ? line_color : washed(line_color);
  return {
    ...placed,
    line: { ...trace.line, color: drawn },
    marker: { ...trace.marker, color: number === 0 && is_color(trace.marker?.color) && !recolor ? trace.marker.color : drawn, ...(number > 0 ? { symbol: open_symbol(trace.marker?.symbol) } : {}) },
    ...(number > 0 ? { fillcolor: with_alpha(drawn, 0.12) } : recolor ? { fillcolor: with_alpha(drawn, 0.5) } : {}),
  };
};


// A number, with its change from the reference's
const NEUTRAL = { color: '#8f99a8' };
const draw_indicator = (trace, reference) => {
  if (!reference || typeof reference.value !== 'number' || typeof trace.value !== 'number') return trace;
  const mode = trace.mode ?? 'number';
  if (mode.includes('delta') && trace.delta?.reference !== undefined) return trace;
  return {
    ...trace,
    mode: mode.includes('delta') ? mode : `${mode}+delta`,
    // not green or red: we don't know if more is better
    delta: { increasing: NEUTRAL, decreasing: NEUTRAL, ...trace.delta, reference: reference.value },
  };
};

// A table with the cells that changed marked, and what the reference had there
const cell_of = (value, column, row) => {
  if (!is_array(value)) return value;
  const list = values(value);
  const of_column = list.length === 1 ? list[0] : list[column];
  if (!is_array(of_column)) return of_column;
  const cells = values(of_column);
  return cells.length === 1 ? cells[0] : cells[row];
};
const draw_table = (trace, reference, highlight) => {
  if (!reference || !same_rows(trace, reference)) return trace;
  const [columns, old_columns] = [trace, reference].map(table => values(table.cells.values).map(column => is_array(column) ? [...values(column)] : [column]));
  let changed = 0;
  const cells = columns.map((column, c) => column.map((value, r) => {
    const old = old_columns[c][r];
    if (String(value) === String(old)) return value;
    changed += 1;
    // a formatted column has to stay numbers
    return cell_of(trace.cells.format, c, 0) ? value : `${value} <span style="opacity:0.6">← ${old}</span>`;
  }));
  if (changed === 0) return trace;
  const fill = columns.map((column, c) => column.map((value, r) => String(value) === String(old_columns[c][r]) ? cell_of(trace.cells.fill?.color, c, r) ?? TRANSPARENT : highlight));
  return { ...trace, cells: { ...trace.cells, values: cells, fill: { ...trace.cells.fill, color: fill } } };
};


// The categories of an axis in the order of the new figure, then those only the others have. Else Plotly orders them
// by the traces it draws first, the references'
const union_categories = arrays => {
  const seen = new Set();
  for (const array of arrays) for (const value of values(array)) if (value !== null && value !== undefined) seen.add(value);
  return [...seen];
};
export const order_categories = (layout, key, arrays) => {
  const axis = layout[key] ?? {};
  if (axis.categoryorder || axis.categoryarray || axis_type(layout, key, arrays) !== 'category') return axis;
  return { ...axis, categoryorder: 'array', categoryarray: union_categories(arrays) };
};

// Both ends of ranges the figures set, so that none is cut: only for ranges that go the same way
export const union_range = ranges => {
  const [first] = ranges;
  const numbers = ranges.every(range => Array.isArray(range) && range.length === 2 && range.every(v => typeof v === 'number'));
  if (!numbers) return first;
  const is_reversed = first[0] > first[1];
  if (ranges.some(range => (range[0] > range[1]) !== is_reversed)) return first;
  const all = ranges.flat();
  return is_reversed ? [Math.max(...all), Math.min(...all)] : [Math.min(...all), Math.max(...all)];
};

const move_ref = (ref, axes) => typeof ref === 'string' ? ref.replace(/^([xy]\d*)( domain)?$/, (all, id, domain) => axes[id] ? `${axes[id]}${domain ?? ''}` : all) : ref;
const shape_key = ({ type, x0, x1, y0, y1, path, xref = 'x', yref = 'y' }) => JSON.stringify([type, x0, x1, y0, y1, path, xref, yref]);
// The shapes of a reference's figure that the new one doesn't have, e.g. where its events are: washed out, dashed
const other_shapes = (shapes, figure, axes, { washed, dash }) => {
  const known = new Set(shapes.map(shape_key));
  return (Array.isArray(figure.layout.shapes) ? figure.layout.shapes : [])
    .map(shape => ({ ...shape, xref: move_ref(shape.xref ?? 'x', axes), yref: move_ref(shape.yref ?? 'y', axes) }))
    .filter(shape => !known.has(shape_key(shape)))
    .map(shape => ({
      ...shape,
      opacity: (shape.opacity ?? 1) * 0.6,
      line: { ...shape.line, color: washed(shape.line?.color ?? '#444'), dash: shape.line?.width === 0 ? undefined : dash },
      fillcolor: washed(shape.fillcolor),
    }));
};


// sides: [{ id, label, color, figure }], the new run's first. `color`: the page's for this result.
// alone: a single side, next to the others' figures: with a single curve, it gets the side's color. Else a figure on
//    its own is as its code drew it.
// hidden: the ids of the sides not to draw, a Set. The others keep their style.
// background: what's behind the plot, unless the figure says. layout: qaboard.yaml's.
// standalone: for an image of the plot, without what the page shows around it: every legend entry says whose it is.
// => { data, layout, sides: [{ id, dash, sample, color, same: [names] }], not_shared: [names of types only drawn for the new run],
//      missing: [{ side, name }] }
//    sides[].sample: what tells its curves apart, 'line', 'marker', 'bar', 'box' (histograms too), or 'none' (tables, numbers)
//    sides[].symbol: of its markers
//    sides[].color: how its curves are colored, undefined when they have several colors
export const merge_figures = (all_sides, { hidden = new Set(), background: page_background = '#ffffff', layout: config_layout, standalone = false, alone: is_alone = false } = {}) => {
  const all_figures = all_sides.map(side => drawn_figure(side.figure));
  const [figure] = all_figures;
  const { series: every_series, dropped } = all_series(all_sides, all_figures);
  // a figure may be light in the dark theme: Plotly.py's always say their colors
  const background = ['plot_bgcolor', 'paper_bgcolor'].map(key => config_layout?.[key] ?? layout_value(figure.layout, key)).find(is_opaque) ?? page_background;
  const cant_share = new Set(unshareable(figure, all_figures.slice(1)));
  const series = every_series.filter(({ trace }) => family_of(trace) && !['table', 'indicator'].includes(family_of(trace)));
  const colorway = color_series(series, all_figures);

  const single = is_single(series.filter(item => family_of(item.trace) !== 'box')) && !series.some(({ trace }) => family_of(trace) === 'box' && series.length > 1);
  const nb_references = all_sides.length - 1;
  const dashes = side_dashes(figure, all_sides);
  // on dark backgrounds, colors get hard to see sooner
  const strength = is_dark_color(background) ? 0.65 : 1;
  const washed_by = amount => color => wash_all(color, amount * strength, background);

  // the color of a series for a side: { color, recolor: over what its trace says, amount: how washed out }
  // a figure's default color isn't a choice: Plotly Express writes it in its traces
  const side_style = (item, side, number) => {
    if (has_colors(item.trace)) return { color: item.color, recolor: false, amount: WASH };
    const picked = item.own_color !== undefined && !(single && colorway.includes(item.own_color));
    if (!single) return { color: item.color, recolor: false, amount: WASH };
    if (!picked) return { color: side.color, recolor: true, amount: WASH_OWN_COLOR };
    if (nb_references === 1) return { color: item.color, recolor: false, amount: WASH };
    // several references, in the page's colors: the new run keeps the figure's, unless one of them has it
    const is_taken = all_sides.slice(1).some(other => similar(other.color, item.color));
    return number === 0 && !is_taken
      ? { color: item.color, recolor: false, amount: 0 }
      : { color: side.color, recolor: true, amount: WASH_OWN_COLOR };
  };

  // how bars, boxes and violins share their positions
  const layout = { ...figure.layout, ...config_layout };
  const barlike = series.filter(({ trace }) => family_of(trace) === 'bar');
  const only_histograms = barlike.length > 0 && barlike.every(({ trace }) => type_of(trace) === 'histogram') && is_single(barlike);
  // { [series index]: the bins of a histogram for all the results }
  const bins = nb_references > 0 && only_histograms
    ? Object.fromEntries(series.map((item, i) => [i, family_of(item.trace) === 'bar' ? share_bins(all_sides.map(side => item.traces[side.id]).filter(Boolean)) : null]))
    : {};
  const mode = bar_mode(layout);
  const arrays = arrays_by_axis(series.flatMap(({ traces }) => Object.values(traces)));
  const is_step = item => {
    const { trace } = item;
    if (type_of(trace) !== 'bar' || trace.base !== undefined || barlike.some(b => b !== item && subplot_of(b.trace).id === subplot_of(trace).id)) return false;
    const position = position_axis(trace);
    const key = axis_key(subplot_of(trace)[position]);
    return values(trace[position]).length >= MIN_BINS && ['linear', 'log', 'date'].includes(axis_type(layout, key, arrays[key] ?? []));
  };
  const boxes = series.filter(({ trace }) => family_of(trace) === 'box');
  const split = nb_references === 1 && layout.violinmode !== 'group' && boxes.length > 0
    && boxes.every(({ trace }) => type_of(trace) === 'violin' && (trace.side ?? 'both') === 'both');
  const box_mode = type => layout_value(layout, `${type}mode`) ?? 'overlay';
  const box_modes = { box: box_mode('box'), violin: box_mode('violin') };
  if (nb_references > 0 && boxes.length > 0) {
    if (boxes.some(({ trace }) => type_of(trace) === 'box')) layout.boxmode = 'group';
    if (boxes.some(({ trace }) => type_of(trace) === 'violin')) layout.violinmode = split ? 'overlay' : 'group';
  }

  const filled_figure = figure.traces.some(trace => trace.stackgroup || (trace.fill && trace.fill !== 'none' && !fills_next(trace)));
  const banded = new Set(all_figures.flatMap(({ traces }) => traces).filter(trace => fills_next(trace) || trace.stackgroup).map(trace => subplot_of(trace).id));

  // the lines drawn, to give another dash to one that would look like another curve
  const placed = [];
  const free_dash = (item, trace, color, dash) => {
    if (!has_lines(trace)) return dash;
    const { id } = subplot_of(trace);
    const is_free = d => !placed.some(p => p.subplot === id && p.item !== item && p.dash === d && similar(p.color, color));
    const found = is_free(dash) ? dash : DASHES.find(is_free) ?? dash;
    placed.push({ subplot: id, item, color, dash: found });
    return found;
  };

  // the figure tells its curves apart by their symbols (Plotly Express writes the default one, a circle, in all of them)
  const symbols = new Set(series.map(({ trace }) => JSON.stringify(trace.marker?.symbol ?? 'circle'))).size > 1;

  const drawn = [];
  const same = Object.fromEntries(all_sides.map(side => [side.id, []]));
  all_sides.forEach((side, number) => series.forEach((item, index) => {
    const trace = item.traces[side.id];
    if (!trace) return;
    const family = family_of(trace);
    const name = series_name(trace);
    const new_side = all_sides[0];
    const new_trace = item.traces[new_side.id];
    const { color, recolor, amount } = side_style(item, side, number);
    // bars and boxes have no dash to tell the references apart
    const washed = washed_by(family === 'line' || recolor ? amount : Math.min(0.65, amount + 0.12 * (number - 1)));
    // the new figure's own dash, for the curves drawn after
    const dash = number === 0 ? trace.line?.dash : free_dash(item, trace, washed(color), dashes[side.id]);
    if (number === 0 && family === 'line' && has_lines(trace)) placed.push({ subplot: subplot_of(trace).id, item, color, dash: trace.line?.dash ?? 'solid' });
    if (hidden.has(side.id)) return;
    if (number > 0 && family === 'line' && new_trace && !hidden.has(new_side.id) && !banded.has(subplot_of(trace).id) && same_data(trace, new_trace)) {
      same[side.id].push(series_name(new_trace));
      return;
    }
    const style = { side, color, washed, dash, number, recolor, index, split, symbols };
    const styled = nb_references === 0 && !(is_alone && recolor)
      ? trace
      : family === 'line'
        ? draw_line(trace, style)
        : family === 'bar'
          ? draw_bar(trace, { ...style, mode, bins: bins[index], step: is_step(item) })
          : draw_box(trace, { ...style, mode: box_modes[type_of(trace)] });
    // one entry for all when they have the same name. Else the reference's says what it was: "person (AP50 0.19)"
    const with_new = number > 0 && new_trace && !hidden.has(new_side.id);
    const own_entry = number > 0 && !!name && (!with_new || name !== series_name(new_trace));
    const full_name = nb_references === 0 ? trace.name : name ? `${side.label} · ${name}` : side.label;
    drawn.push({
      number, index, family, item,
      trace: {
        ...styled,
        ...(nb_references > 0 ? {
          name: number === 0 && name && !standalone ? trace.name : full_name,
          ...with_hover(trace, full_name),
          // Plotly remembers what people hid by it. It uses it in CSS selectors too: only letters, digits and -
          uid: `${side.id.replace(/\W+/g, '-')}-${index}`,
          // a click on the legend hides the curve of all the results
          legendgroup: trace.legendgroup || `series ${index}`,
          legendrank: trace.legendrank ?? 1000 + index + number / 100,
          ...(number > 0 && !own_entry && !standalone ? { showlegend: false } : {}),
        } : {}),
      },
    });
  }));

  // the references' lines under the new run's, but over its areas. Those of a result stay in order: bands fill to the
  // trace before them. (Not with `zorder`: it breaks the areas of stacks)
  const lines = drawn.filter(({ family }) => family === 'line');
  // a band's first line has nothing before it in its own figure: it must not fill to another's
  const is_first = ({ number, trace }, i) => !lines.slice(0, i).some(l => l.number === number && subplot_of(l.trace).id === subplot_of(trace).id);
  const line_traces = lines.map((line, i) => fills_next(line.trace) && line.trace.fill !== 'tonext' && is_first(line, i)
    ? { ...line, trace: { ...line.trace, fill: line.trace.fill.replace('tonext', 'tozero') } }
    : line)
    .toSorted((a, b) => filled_figure ? a.number - b.number : b.number - a.number);
  const others = drawn.filter(({ family }) => family !== 'line').toSorted((a, b) => a.index - b.index || a.number - b.number);

  // what isn't drawn with the others': as in the new run's figure, with what changed when we can say it
  const reference = all_sides.slice(1).findIndex(side => !hidden.has(side.id)) + 1;
  const alone = figure.traces.filter(trace => !series.some(item => item.traces[all_sides[0].id] === trace)).map(trace => {
    const old = reference > 0 && !hidden.has(all_sides[0].id) ? nth_of_type(all_figures[reference], trace)[nth_of_type(figure, trace).indexOf(trace)] : undefined;
    if (family_of(trace) === 'indicator') return draw_indicator(trace, old);
    if (family_of(trace) === 'table') return draw_table(trace, old, with_alpha(all_sides[reference]?.color, 0.18));
    return trace;
  });

  const top = top_margin(layout);
  if (top !== undefined) layout.margin = { ...layout.margin, t: top };
  // the axes: all of them make room for their labels, not only the first ones
  for (const key of Object.keys(layout)) if (is_axis_key(key)) layout[key] = { automargin: true, ...layout[key] };
  for (const key of ['xaxis', 'yaxis', ...Object.keys(arrays)]) layout[key] ??= { automargin: true };
  if (nb_references > 0) {
    for (const [key, list] of Object.entries(arrays)) layout[key] = order_categories(layout, key, list);
    const shapes = Array.isArray(layout.shapes) ? [...layout.shapes] : [];
    all_sides.slice(1).forEach((side, i) => {
      const subplots = match_subplots(figure, all_figures[i + 1]);
      const axes = {};
      for (const { id, kind, x, y } of all_figures[i + 1].traces.map(subplot_of))
        if (kind === 'cartesian' && subplots.has(id)) Object.assign(axes, { [x]: subplots.get(id).x, [y]: subplots.get(id).y });
      if (!hidden.has(side.id)) {
        shapes.push(...other_shapes(shapes, all_figures[i + 1], axes, { washed: washed_by(WASH), dash: dashes[side.id] }));
      }
      for (const [from, to] of Object.entries(axes)) {
        const [range, other_range] = [layout[axis_key(to)]?.range, all_figures[i + 1].layout[axis_key(from)]?.range];
        if (range && other_range && !config_layout?.[axis_key(to)]?.range) layout[axis_key(to)] = { ...layout[axis_key(to)], range: union_range([range, other_range]) };
      }
    });
    if (shapes.length > 0) layout.shapes = shapes;
    // legend entries of the same curve follow each other, without a gap
    layout.legend = { tracegroupgap: 0, ...layout.legend };
    if (standalone) layout.showlegend = true;
    else if (single && layout.showlegend === undefined) layout.showlegend = false;
    // the values of all the results at the pointer's x, in one label
    const curves = drawn.length > 0 && alone.length === 0 && drawn.every(({ trace }) => ['scatter', 'scattergl'].includes(trace.type ?? 'scatter') && has_lines(trace) && trace.hoverinfo !== 'skip');
    if (curves && drawn.length <= 12 && layout.hovermode === undefined) layout.hovermode = 'x unified';
  }

  const of_lines = series.filter(({ trace }) => family_of(trace) === 'line');
  const sample = series.length === 0 ? 'none' : of_lines.length === 0 ? (barlike.length > 0 && !series.some((item, i) => bins[i] || is_step(item)) ? 'bar' : 'box') : of_lines.some(({ trace }) => has_lines(trace)) ? 'line' : 'marker';
  return {
    data: [...alone, ...others.map(d => d.trace), ...line_traces.map(d => d.trace)],
    layout,
    sides: all_sides.map((side, number) => ({
      id: side.id,
      dash: number === 0 ? 'solid' : dashes[side.id],
      sample,
      symbol: number > 0 && !symbols ? SYMBOLS[(number - 1) % SYMBOLS.length] : undefined,
      color: single && series.length > 0 ? side_colors(series, side, number, side_style, washed_by) : undefined,
      same: [...new Set(same[side.id])],
    })),
    not_shared: [...new Set([...cant_share].filter(trace => family_of(trace) !== 'indicator').map(type_name))],
    missing: dropped.map(({ side, trace }) => ({ side: side.id, name: series_name(trace) || type_of(trace) })),
  };
};

// the color of a side's curves, when they all have the same
const side_colors = (series, side, number, side_style, washed_by) => {
  if (series.some(({ trace }) => is_array(trace.marker?.color))) return undefined;
  const colors = new Set(series.map(item => {
    const { color, amount } = side_style(item, side, number);
    return number === 0 ? color : washed_by(amount)(color);
  }));
  return colors.size === 1 ? [...colors][0] : undefined;
};
