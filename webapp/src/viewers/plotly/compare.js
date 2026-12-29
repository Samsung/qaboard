// How a figure is compared with the references': all on the same axes ('overlay'), or each on its own ('side-by-side').
// On the same axes, the change is where the curves part, so it's the default, unless the figures would hide each other
// or don't have the same axes. qaboard.yaml's `side_by_side` only says what people see first: their own choice wins (choice.js).
import { arrays_by_axis, axis_key, axis_type, is_array, is_drawn, layout_value, subplot_of, traces_of, type_of, values } from './figure';
import { match_subplots } from './match';

// How each type of trace shares its axes with the other results': see merge.js. The others can't.
const FAMILIES = {
  scatter: 'line', scattergl: 'line', scatter3d: 'line', scatterpolar: 'line', scatterpolargl: 'line',
  scatterternary: 'line', scattersmith: 'line', scattergeo: 'line', scattermap: 'line', scattermapbox: 'line',
  bar: 'bar', histogram: 'bar', box: 'box', violin: 'box',
  indicator: 'indicator', table: 'table',
};
export const family_of = trace => FAMILIES[type_of(trace)];

const TYPE_NAMES = {
  heatmap: 'heatmaps', image: 'images', contour: 'contours', histogram2d: 'heatmaps', histogram2dcontour: 'contours', surface: 'surfaces',
  pie: 'pies', sunburst: 'sunbursts', treemap: 'treemaps', icicle: 'icicles', sankey: 'Sankey diagrams', choropleth: 'maps', choroplethmap: 'maps',
  densitymap: 'maps', parcoords: 'parallel coordinates', splom: 'scatter matrices', candlestick: 'candlesticks', ohlc: 'price charts',
  waterfall: 'waterfalls', funnel: 'funnels', funnelarea: 'funnels', mesh3d: 'meshes', table: 'tables with other rows',
};
export const type_name = trace => TYPE_NAMES[type_of(trace)] ?? `${type_of(trace)} plots`;

// With more curves than this in a subplot, twice as many or more wouldn't be readable
const MAX_SERIES = 10;

export const drawn_figure = figure => ({ traces: traces_of(figure).filter(is_drawn), layout: figure?.layout ?? {} });

// Two tables with the same columns, and the same rows (their first column says which)
const table_text = value => JSON.stringify([].concat(is_array(value) ? [...values(value)] : value ?? []));
export const same_rows = (table, other) => {
  const [cells, other_cells] = [values(table?.cells?.values), values(other?.cells?.values)];
  return cells.length > 0 && cells.length === other_cells.length
    && table_text(table.header?.values) === table_text(other.header?.values)
    && table_text(cells[0]) === table_text(other_cells[0]);
};
// the tables of the other figure at the same place
export const nth_of_type = (figure, trace) => figure.traces.filter(t => type_of(t) === type_of(trace));

const can_share = (trace, figure, others) => {
  const family = family_of(trace);
  if (family !== 'table') return !!family;
  const index = nth_of_type(figure, trace).indexOf(trace);
  // with more results than two, a cell would have to say too much
  return others.length === 1 && same_rows(trace, nth_of_type(others[0], trace)[index]);
};
// The traces of a figure that can't be drawn on the same axes as the others'
export const unshareable = (figure, others) => figure.traces.filter(trace => !can_share(trace, figure, others));

const has_menus = ({ layout }) => [layout.updatemenus, layout.sliders].some(list => Array.isArray(list) && list.length > 0);

// Why the figures are better side by side, in words that follow "Side by side by default: ". undefined: they aren't
const reason_apart = (figure, others) => {
  const cant = unshareable(figure, others)[0] ?? others.flatMap(other => unshareable(other, [figure]))[0];
  if (cant) return `${type_name(cant)} would hide each other on the same axes`;
  if ([figure, ...others].some(has_menus)) return "the figure's own buttons and sliders only know its own curves";
  const counts = {};
  for (const trace of figure.traces)
    if (family_of(trace) === 'line') counts[subplot_of(trace).id] = (counts[subplot_of(trace).id] ?? 0) + 1;
  if (Math.max(0, ...Object.values(counts)) > MAX_SERIES) return `with more than ${MAX_SERIES} curves, the figures would be hard to read on the same axes`;
  const arrays = arrays_by_axis(figure.traces);
  for (const other of others) {
    const subplots = match_subplots(figure, other);
    // (without a trace, there is nothing to miss, e.g. a run that just started)
    if (figure.traces.length > 0 && other.traces.some(trace => !subplots.has(subplot_of(trace).id))) return "the figures don't have the same subplots";
    const other_arrays = arrays_by_axis(other.traces);
    for (const [id, subplot] of subplots) {
      const from = other.traces.map(subplot_of).find(s => s.id === id);
      if (from?.kind !== 'cartesian') continue;
      for (const dimension of ['x', 'y']) {
        const [key, other_key] = [axis_key(subplot[dimension]), axis_key(from[dimension])];
        const [type, other_type] = [axis_type(figure.layout, key, arrays[key] ?? []), axis_type(other.layout, other_key, other_arrays[other_key] ?? [])];
        if (type && other_type && type !== other_type) return `their ${dimension} axes aren't of the same type (${type}, ${other_type})`;
      }
    }
  }
  return undefined;
};

// figures: the new run's, then the references'. side_by_side: what qaboard.yaml says (true, false, or nothing: QA-Board
// picks). choice: what people picked ('overlay', 'side-by-side' or nothing).
// => { view, by_default: the view without people's choice, can_overlay, reason: why they're side by side by default }
export const comparison_plan = (figures, { side_by_side, choice } = {}) => {
  const [figure, ...others] = figures.map(drawn_figure);
  if (others.length === 0) return { view: 'overlay', by_default: 'overlay', can_overlay: true };
  const can_overlay = figure.traces.length === 0 || unshareable(figure, others).length < figure.traces.length;
  const reason = side_by_side === true ? undefined : side_by_side === false && can_overlay ? undefined : reason_apart(figure, others);
  const by_default = side_by_side === true || !can_overlay || reason ? 'side-by-side' : 'overlay';
  return { view: choice === 'side-by-side' || (choice === 'overlay' && can_overlay) ? choice : by_default, by_default, can_overlay, reason };
};

// 'group' unless the figure says otherwise, like Plotly
export const bar_mode = layout => layout_value(layout, 'barmode') ?? 'group';
