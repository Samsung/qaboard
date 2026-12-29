// Reads Plotly figures ({ data, layout }) without drawing them: the values of their traces, their subplots and their axes.
// Pure functions, the figures aren't changed.

// Plotly.py 6 and later saves NumPy arrays as { dtype: 'f8', bdata: base64, shape? }
const DTYPES = {
  i1: Int8Array, u1: Uint8Array, u1c: Uint8ClampedArray, i2: Int16Array, u2: Uint16Array,
  i4: Int32Array, u4: Uint32Array, f4: Float32Array, f8: Float64Array,
};
const decoded = new WeakMap();
const no_values = [];
// The values of a trace's attribute, as an array (of rows, for lists of lists; flat for 2D NumPy arrays). [] when it isn't one
export const values = array => {
  if (Array.isArray(array) || ArrayBuffer.isView(array)) return array;
  if (!array || typeof array !== 'object' || typeof array.bdata !== 'string') return no_values;
  if (!decoded.has(array)) {
    let result = no_values;
    try {
      const Typed = DTYPES[String(array.dtype).replace(/^[<|=]/, '')];
      if (Typed) result = new Typed(Uint8Array.from(atob(array.bdata), char => char.charCodeAt(0)).buffer);
    } catch { /* not what it says: like an attribute that isn't an array */ }
    decoded.set(array, result);
  }
  return decoded.get(array);
};
export const is_array = value => Array.isArray(value) || ArrayBuffer.isView(value) || typeof value?.bdata === 'string';

export const type_of = trace => trace?.type ?? 'scatter';
// a trace the figure doesn't draw nor list in its legend
export const is_drawn = trace => !!trace && typeof trace === 'object' && trace.visible !== false;

// A figure's data is a list of traces. Some files have a single trace
export const traces_of = figure => (Array.isArray(figure?.data) ? figure.data : figure?.data ? [figure.data] : []).filter(trace => trace && typeof trace === 'object');


// Where a trace is drawn: { id, kind, x, y }. kind: 'cartesian' (x and y: 'x', 'y2'...), 'scene', 'polar'... or 'domain'
// for the traces that take a part of the figure for themselves (pies, tables...)
const SUBPLOTS = {
  scatter3d: 'scene', surface: 'scene', mesh3d: 'scene', cone: 'scene', streamtube: 'scene', volume: 'scene', isosurface: 'scene',
  scatterpolar: 'polar', scatterpolargl: 'polar', barpolar: 'polar', scatterternary: 'ternary', scattersmith: 'smith',
  scattergeo: 'geo', choropleth: 'geo',
  scattermap: 'map', choroplethmap: 'map', densitymap: 'map', scattermapbox: 'mapbox', choroplethmapbox: 'mapbox', densitymapbox: 'mapbox',
  pie: 'domain', sunburst: 'domain', treemap: 'domain', icicle: 'domain', funnelarea: 'domain', sankey: 'domain',
  table: 'domain', indicator: 'domain', parcoords: 'domain', parcats: 'domain',
  splom: 'domain',
};
export const subplot_of = trace => {
  const kind = SUBPLOTS[type_of(trace)] ?? 'cartesian';
  if (kind === 'cartesian') {
    const x = trace.xaxis ?? 'x', y = trace.yaxis ?? 'y';
    return { id: `${x}${y}`, kind, x, y };
  }
  // the attribute is named after the subplot for scenes and maps of countries, else it's `subplot`
  const id = kind === 'domain' ? 'domain' : (kind === 'scene' ? trace.scene : kind === 'geo' ? trace.geo : trace.subplot) ?? kind;
  return { id, kind };
};

// 'x2' -> 'xaxis2', its key in the layout
export const axis_key = id => `${id[0]}axis${id.slice(1)}`;
export const axis_id = key => key.replace('axis', '');
export const is_axis_key = key => /^[xy]axis\d*$/.test(key);

// What the figure's template (Plotly.py always saves one) and the layout say, the layout's wins
export const layout_value = (layout, key) => layout?.[key] ?? layout?.template?.layout?.[key];

// Plotly's default colors, and those of figures that don't set theirs: the figure's own, or its template's
const DEFAULT_COLORWAY = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'];
export const colorway_of = layout => {
  const colorway = layout_value(layout, 'colorway');
  return Array.isArray(colorway) && colorway.length > 0 ? colorway : DEFAULT_COLORWAY;
};

// A title as Plotly writes them ({ text }), or a string like older figures
export const title_text = title => {
  const text = typeof title === 'object' ? title?.text : title;
  return text === undefined || text === null ? '' : String(text).replace(/<br\s*\/?>/gi, ' ').replace(/<[^>]*>/g, '').trim();
};

// Plotly keeps 100 px above every figure, for a title. Without one, or anything else above the axes, there's room for subplots'
// titles and the mode bar only (legends, menus and labels at the top make theirs). undefined: the figure's or Plotly's margin
export const top_margin = layout => {
  if (layout_value(layout, 'margin')?.t !== undefined || title_text(layout_value(layout, 'title'))) return undefined;
  const above = (Array.isArray(layout?.annotations) ? layout.annotations : []).some(note => String(note?.yref ?? '') === 'paper' && note.y > 1);
  return above ? undefined : 40;
};


const is_number_like = value => typeof value === 'number' || (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)));
const is_date_like = value => typeof value === 'string' && /^\s*[-+]?\d{4}(-\d\d?(-\d\d?([ Tt]\d.*)?)?)?\s*$/.test(value);

// 'linear', 'log', 'date', 'category', 'multicategory': the axis' type, like Plotly guesses it. undefined without values
export const axis_type = (layout, key, arrays) => {
  const type = layout?.[key]?.type;
  if (type && type !== '-') return type;
  const all = arrays.map(values).filter(array => array.length > 0);
  if (all.length === 0) return undefined;
  if (all.some(array => is_array(array[0]))) return 'multicategory';
  let numbers = 0, dates = 0, words = 0;
  for (const array of all) {
    // as many as Plotly looks at
    const step = Math.max(1, Math.floor(array.length / 1000));
    for (let i = 0; i < array.length; i += step) {
      const value = array[i];
      if (value === null || value === undefined || value === '') continue;
      if (is_date_like(value) && !is_number_like(value)) dates += 1;
      else if (is_number_like(value)) numbers += 1;
      else words += 1;
    }
  }
  if (numbers + dates + words === 0) return undefined;
  if (dates > numbers + words) return 'date';
  return words * 2 > numbers ? 'category' : 'linear';
};


// Which of a cartesian trace's dimensions its bars (or boxes...) are lined up along: 'x', or 'y' for horizontal ones
export const position_axis = trace => {
  if (trace.orientation === 'h') return 'y';
  if (trace.orientation === 'v') return 'x';
  if (type_of(trace) === 'histogram') return trace.x === undefined && trace.y !== undefined ? 'y' : 'x';
  if (['box', 'violin'].includes(type_of(trace))) return trace.y === undefined && trace.x !== undefined ? 'y' : 'x';
  return 'x';
};

// The arrays a figure's traces have along each axis: { xaxis: [array...], yaxis2: [...] }
export const arrays_by_axis = traces => {
  const by_axis = {};
  for (const trace of traces) {
    const { kind, x, y } = subplot_of(trace);
    if (kind !== 'cartesian') continue;
    for (const [dimension, id] of [['x', x], ['y', y]])
      if (is_array(trace[dimension])) (by_axis[axis_key(id)] ??= []).push(trace[dimension]);
  }
  return by_axis;
};


// The same data, whatever the style. Traces are compared by the attributes that place them
const DATA_KEYS = ['x', 'y', 'z', 'r', 'theta', 'a', 'b', 'c', 'lat', 'lon', 'locations', 'values', 'labels', 'x0', 'y0', 'dx', 'dy', 'base'];
const same_values = (a, b) => {
  if (a === b) return true;
  if (typeof a?.bdata === 'string' && typeof b?.bdata === 'string' && a.dtype === b.dtype) return a.bdata === b.bdata;
  if (is_array(a) && is_array(b)) {
    const [values_a, values_b] = [values(a), values(b)];
    if (values_a.length !== values_b.length) return false;
    for (let i = 0; i < values_a.length; i++)
      if (!same_values(values_a[i], values_b[i])) return false;
    return true;
  }
  return typeof a === 'number' && typeof b === 'number' && Number.isNaN(a) && Number.isNaN(b);
};
export const same_data = (a, b) => type_of(a) === type_of(b) && DATA_KEYS.every(key => same_values(a[key], b[key]));
