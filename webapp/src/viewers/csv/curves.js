// A table's columns as curves: which column is the axis, which ones share a plot, and the Plotly figure. Pure JS.
// The figure of each result has the same plots at the same places: ../plotly/ then compares them like any figures.
import { column_index } from "./parse";

export const ROWS = 'row'; // the axis when no column is: the rows' numbers

const AXIS_NAME = /^#?\s*(time|t|timestamp|datetime|date|elapsed|seconds|secs?|step|steps|iter|iters|iteration|iterations|epoch|frame|sample|freq|frequency|wavelength|wavenumber|distance|cycle)\b/i;
// what counts rows in lists: peaks, detections...
const LIST_NAME = /^#?\s*(|id|no|nr|index|idx|rank|peak|key|name|label|class|channel|test|case|column 1)\s*\.?\s*(id|no|nr|number|#)?$/i;
// "elapsed_time_s", "Time (s)", "simTime"
const words = name => name.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_\-.]+/g, ' ').trim();
const is_axis_name = name => AXIS_NAME.test(words(name)) || /\b(time|step|iteration)\b/i.test(words(name));

const can_be_axis = column => column.kind === 'number' || column.kind === 'date';

// Always up, or always down. The same value twice in a row is fine: loggers round their time
const is_sorted = column => {
  const { values, kind } = column;
  const value = kind === 'date' ? r => Date.parse(values[r]) : r => values[r];
  if (values.length < 2) return false;
  let direction = 0;
  let same = 0;
  for (let r = 1; r < values.length; r++) {
    const step = value(r) - value(r - 1);
    if (step !== step) return false;
    if (step === 0) { same++; continue; }
    if (direction !== 0 && Math.sign(step) !== direction) return false;
    direction = Math.sign(step);
  }
  return direction !== 0 && same < values.length / 2;
};

// The index of the column used as axis, or -1: the rows' numbers. wanted: its name, from qaboard.yaml or people
export const axis_column = (table, wanted) => {
  if (wanted === ROWS && column_index(table, ROWS) < 0) return -1;
  const asked = column_index(table, wanted);
  if (asked >= 0) return asked;
  const named = table.columns.findIndex(column => can_be_axis(column) && is_axis_name(column.name) && is_sorted(column));
  if (named >= 0) return named;
  return can_be_axis(table.columns[0]) && !LIST_NAME.test(words(table.columns[0].name)) && is_sorted(table.columns[0]) ? 0 : -1;
};

export const axis_choices = table => table.columns.filter(can_be_axis).map(column => column.name);

// The names of the columns to draw: those asked for, else all the columns of numbers
export const curve_columns = (table, x, wanted) => {
  const axis = axis_column(table, x);
  if (wanted?.length > 0)
    return [...new Set(wanted.map(name => column_index(table, name)))].filter(c => c >= 0 && c !== axis && table.columns[c].kind === 'number').map(c => table.columns[c].name);
  return table.columns.filter((column, c) => c !== axis && column.kind === 'number' && !(axis < 0 && LIST_NAME.test(words(column.name)))).map(column => column.name);
};

// What people see first: curves for what was logged along something, a table for lists of things
const MIN_NAMED_ROWS = 3;
const MIN_ROWS = 50;
export const opens_on = (table, { x, columns, row_key } = {}) => {
  if (curve_columns(table, x, columns).length === 0 || table.length < 2) return 'table';
  if (x) return 'curves';
  if (row_key) return 'table';
  const axis = axis_column(table);
  if (axis < 0) return 'table';
  if (is_axis_name(table.columns[axis].name)) return table.length >= MIN_NAMED_ROWS ? 'curves' : 'table';
  return table.length >= MIN_ROWS && table.columns.every(column => column.kind !== 'text') ? 'curves' : 'table';
};


// ==== Plots ====
const extent = values => {
  let min = Infinity, max = -Infinity;
  for (const v of values) {
    if (v === Infinity || v === -Infinity) continue;
    if (v < min) min = v;
    if (v > max) max = v;
  }
  return min <= max ? { min, max } : null;
};
// Residuals, spectra: values above 0 that span three decades or more
const LOG_SPAN = 1000;
const is_log = ({ min, max }) => min > 0 && max / min >= LOG_SPAN;
const merged = (a, b) => ({ min: Math.min(a.min, b.min), max: Math.max(a.max, b.max) });
const size = ({ min, max }, log) => log ? Math.log(max / min) : max - min;
// On the same axes, each curve must keep a good part of the height: a voltage next to a temperature would be flat
const MIN_SHARE = 0.25;
const can_share = (a, b) => {
  if (a.unit && b.unit && a.unit !== b.unit) return false;
  if (a.log !== b.log) return false;
  const all = size(merged(a.range, b.range), a.log);
  return all === 0 || [a.range, b.range].every(range => size(range, a.log) / all >= MIN_SHARE);
};
const MAX_CURVES = 8; // per plot

// The plots: [{ names, unit, log, range, title? }]. log: false to never use a log axis. tables: the new run's first, a column's range is from the first that has it.
export const plan_plots = (tables, names, { log = true } = {}) => {
  const plots = [];
  for (const name of names) {
    const ranges = tables.map(table => table.columns[column_index(table, name)]).filter(column => column?.kind === 'number')
      .map(column => ({ unit: column.unit, range: extent(column.values) })).filter(({ range }) => range);
    if (ranges.length === 0) continue;
    const [{ unit, range }] = ranges;
    // a reference with a 0 or less: a log axis would hide it
    const curve = { unit, range, log: log && is_log(range) && ranges.every(other => other.range.min > 0) };
    const same = plots.find(plot => plot.names.length < MAX_CURVES && can_share(plot, curve));
    if (same) {
      same.names.push(name);
      same.range = merged(same.range, range);
      same.unit ??= unit;
    } else plots.push({ names: [name], ...curve });
  }
  return plots;
};

// At most this many points per curve: more than a plot has pixels. Each step keeps its lowest and highest values, so
// that a spike still shows
export const MAX_POINTS = 4000;
export const thin = (x, y) => {
  if (y.length <= MAX_POINTS) return { x: Array.from(x), y: Array.from(y, v => Number.isFinite(v) ? v : null) };
  const steps = MAX_POINTS / 2;
  const kept = { x: [], y: [] };
  const add = r => { kept.x.push(x[r]); kept.y.push(Number.isFinite(y[r]) ? y[r] : null); };
  for (let step = 0; step < steps; step++) {
    const from = Math.floor(step * y.length / steps), to = Math.floor((step + 1) * y.length / steps);
    let low = -1, high = -1;
    for (let r = from; r < to; r++) {
      if (!Number.isFinite(y[r])) continue;
      if (low < 0 || y[r] < y[low]) low = r;
      if (high < 0 || y[r] > y[high]) high = r;
    }
    // nothing: a gap
    if (low < 0) add(from);
    else if (low === high) add(low);
    else { add(Math.min(low, high)); add(Math.max(low, high)); }
  }
  return kept;
};

// Plotly reads some HTML in texts: files' names are only texts
const escape_html = text => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;');

const PLOT_HEIGHT = 170;
const ALONE_HEIGHT = 300;
const MARGIN = { t: 26, b: 42 };
const GAP = 40; // between plots: the title of the one below
const TWO_COLUMNS_FROM = 640;

// The Plotly figure of a table. width: decides how many plots are next to each other. x_axis: Plotly's settings of the axis
export const curves_figure = (table, plots, { x, width, x_axis }) => {
  const axis = axis_column(table, x);
  const axis_title = axis >= 0 ? table.columns[axis].name : 'Row';
  const x_values = axis >= 0 ? table.columns[axis].values : Float64Array.from({ length: table.length }, (_, r) => r + 1);
  const columns = plots.length >= 4 && width >= TWO_COLUMNS_FROM ? 2 : 1;
  const rows = Math.ceil(plots.length / columns);
  const inner = plots.length === 1 ? ALONE_HEIGHT : rows * PLOT_HEIGHT + (rows - 1) * GAP;
  const has_legend = plots.some(plot => plot.names.length > 1);
  const margin = { l: 56, r: 12, ...MARGIN, b: MARGIN.b + (has_legend ? 26 : 0) };
  const layout = {
    height: inner + margin.t + margin.b,
    margin,
    annotations: [],
    showlegend: has_legend,
    legend: { orientation: 'h', x: 0, yref: 'container', y: 0, yanchor: 'bottom', font: { size: 11 } },
  };
  const data = [];
  plots.forEach((plot, i) => {
    const n = i === 0 ? '' : i + 1;
    const [row, column] = [Math.floor(i / columns), i % columns];
    const top = 1 - row * (PLOT_HEIGHT + GAP) / inner;
    const y_domain = plots.length === 1 ? [0, 1] : [Math.max(0, top - PLOT_HEIGHT / inner), top];
    const x_domain = columns === 1 ? [0, 1] : column === 0 ? [0, 0.46] : [0.54, 1];
    const is_last = i + columns >= plots.length;
    layout[`xaxis${n}`] = {
      ...x_axis, domain: x_domain, anchor: `y${n}`, showticklabels: is_last,
      ...(i > 0 ? { matches: 'x' } : {}),
      ...(is_last ? { title: { text: escape_html(axis_title), font: { size: 11 }, standoff: 6 } } : {}),
    };
    layout[`yaxis${n}`] = {
      domain: y_domain, anchor: `x${n}`,
      ...(plot.log ? { type: 'log', exponentformat: 'power', dtick: Math.max(1, Math.ceil(Math.log10(plot.range.max / plot.range.min) / 5)) } : {}),
      ...(plot.unit && plot.names.length > 1 ? { title: { text: escape_html(plot.unit), font: { size: 11 }, standoff: 4 } } : {}),
    };
    // a name often says its unit already
    const [name] = plot.names;
    const title = plot.title ?? (plot.names.length > 1 ? '' : plot.unit && !name.includes(plot.unit) ? `${name} (${plot.unit})` : name);
    if (title) layout.annotations.push({
      text: escape_html(title), showarrow: false, font: { size: 12 },
      xref: 'paper', yref: 'paper', x: (x_domain[0] + x_domain[1]) / 2, y: y_domain[1], xanchor: 'center', yanchor: 'bottom',
    });
    for (const name of plot.names) {
      const y = table.columns[column_index(table, name)];
      if (y?.kind !== 'number') continue;
      data.push({
        type: 'scatter', mode: 'lines', name: escape_html(name), ...thin(x_values, y.values),
        xaxis: `x${n}`, yaxis: `y${n}`, line: { width: 1.5 }, showlegend: plot.names.length > 1,
      });
    }
  });
  return { data, layout };
};
