// NetCDF's variables as fields, whatever file they're in (netcdf.js): which are fields, their axes and which way they go,
// their missing values and units. By the CF conventions, http://cfconventions.org, and drawn like xarray does: x to the
// right, y up. Depths and pressures go down.
import { plane_of } from './values';

const NUMBERS = /^(int|uint|float)\d+$/;
const first = value => (value !== null && typeof value === 'object' ? value[0] : value);
const text = value => (typeof value === 'string' ? value : undefined);
const number = value => {
  const n = first(value);
  return typeof n === 'number' || typeof n === 'bigint' ? Number(n) : undefined;
};
const list = value => (value === undefined || value === null ? [] : typeof value === 'object' ? Array.from(value, Number) : typeof value === 'string' ? [] : [Number(value)]);

const X = { units: /^degrees?_?(e|east)$/i, standard: /^(longitude|grid_longitude|projection_x_coordinate)$/, names: /^(x|lon|longitude|nav_lon|easting)$/i };
const Y = { units: /^degrees?_?(n|north)$/i, standard: /^(latitude|grid_latitude|projection_y_coordinate)$/, names: /^(y|lat|latitude|nav_lat|northing)$/i };
const is_axis = ({ units, standard, names }, letter, name, attributes = {}) => (attributes.axis ? attributes.axis === letter
  : units.test(text(attributes.units) ?? '') || standard.test(text(attributes.standard_name) ?? '') || names.test(name));
const PRESSURE = /^(pa|hpa|mbar|millibars?|bar|dbar|kpa)$/i;
const goes_down = attributes => text(attributes?.positive)?.toLowerCase() === 'down' || (!attributes?.positive && PRESSURE.test(text(attributes?.units) ?? ''));

// What netCDF writes where nothing was written, when the variable doesn't say another value
const DEFAULT_FILL = {
  int16: -32767, uint16: 65535, int32: -2147483647, uint32: 4294967295, int64: Number(-9223372036854775806n), uint64: Number(18446744073709551614n),
  float32: Math.fround(9.969209968386869e36), float64: 9.969209968386869e36,
};
// _Unsigned: "true": the file has unsigned integers in a signed type, and so are the attributes about the values as they're
// written: `unsigned` gives the number meant. Like netCDF4 and xarray, no default there.
const missing_of = (type, attributes, unsigned) => {
  const raw = value => (unsigned ? list(value).map(unsigned) : list(value));
  const fills = [...raw(attributes._FillValue), ...raw(attributes.missing_value)];
  if (!unsigned && !list(attributes._FillValue).length && DEFAULT_FILL[type] !== undefined) fills.push(DEFAULT_FILL[type]);
  const range = raw(attributes.valid_range);
  const [low, high] = range.length === 2 ? range : [raw(attributes.valid_min)[0], raw(attributes.valid_max)[0]];
  const values = new Set(type === 'float32' ? fills.flatMap(fill => [fill, Math.fround(fill)]) : fills);
  if (!values.size && low === undefined && high === undefined) return undefined;
  return value => values.has(value) || value < low || value > high;
};

// entries: [{ name, type, dimensions: [{ name, size }], attributes, values() (all of them, flat), slab(at) }]
// slab(at): at has an index per dimension, null for the two kept: { source: array or { at(i) }, in the file's order }
export const cf_variables = entries => {
  const by_name = new Map(entries.map(entry => [entry.name, entry]));
  const folder = name => name.slice(0, name.lastIndexOf('/') + 1);
  // a coordinate is in the same group, or above
  const lookup = (name, from) => {
    for (let at = folder(from); ; at = folder(at.slice(0, -1))) {
      if (by_name.has(at + name)) return by_name.get(at + name);
      if (!at) return undefined;
    }
  };
  const coordinate = (dimension, from) => {
    const entry = lookup(dimension.name, from);
    return entry && entry.dimensions.length === 1 && entry.dimensions[0].size === dimension.size && NUMBERS.test(entry.type) ? entry : null;
  };
  const cached = new Map();
  const coordinate_values = entry => {
    if (!cached.has(entry.name)) {
      const { scale_factor, add_offset } = entry.attributes;
      const values = entry.values();
      cached.set(entry.name, Float64Array.from(values, v => Number(v) * (number(scale_factor) ?? 1) + (number(add_offset) ?? 0)));
    }
    return cached.get(entry.name);
  };

  // what describes the others comes last, or not at all: bounds, the coordinates of curvilinear grids
  const bounds = new Set();
  const auxiliary = new Set();
  for (const entry of entries) {
    for (const key of ['bounds', 'climatology']) if (text(entry.attributes[key])) bounds.add(lookup(entry.attributes[key], entry.name)?.name);
    for (const name of (text(entry.attributes.coordinates) ?? '').split(/\s+/)) if (name) auxiliary.add(lookup(name, entry.name)?.name);
  }

  const variables = [];
  for (const entry of entries) {
    const { name, type, dimensions, attributes } = entry;
    if (!NUMBERS.test(type) || dimensions.length < 2 || bounds.has(name) || dimensions.some(({ size }) => !size)) continue;
    const coordinates = dimensions.map(dimension => coordinate(dimension, name));
    const find = (axis, letter) => dimensions.findIndex((dimension, i) => is_axis(axis, letter, dimension.name, coordinates[i]?.attributes));
    let [x, y] = [find(X, 'X'), find(Y, 'Y')];
    // a section, e.g. (level, lat): the last two dimensions, as they are
    if (x < 0 || y < 0) [y, x] = [dimensions.length - 2, dimensions.length - 1];
    const [width, height] = [dimensions[x].size, dimensions[y].size];
    const axis_of = i => {
      const found = coordinates[i];
      return found ? { name: dimensions[i].name, unit: text(found.attributes.units), calendar: text(found.attributes.calendar), values: coordinate_values(found) } : null;
    };
    const stepped = dimensions.map((_, i) => i).filter(i => i !== x && i !== y);
    const all_values = 2 ** Number(type.replace(/\D/g, ''));
    const unsigned = String(first(attributes._Unsigned)).toLowerCase() === 'true' && type.startsWith('int') ? v => (v < 0 ? v + all_values : v) : null;
    const missing = missing_of(type, attributes, unsigned);
    // like the values: xarray reads float32 for small integers, we keep float64
    const [scale, add] = [number(attributes.scale_factor) ?? 1, number(attributes.add_offset) ?? 0];
    const positions_of = () => (text(attributes.coordinates) ?? '').split(/\s+/).map(other => other && lookup(other, name))
      .filter(other => other && other.dimensions.length === 2 && NUMBERS.test(other.type) && [x, y].every(i => other.dimensions.some(({ name: theirs }) => theirs === dimensions[i].name)));
    variables.push({
      name,
      label: text(attributes.long_name) ?? text(attributes.standard_name)?.replaceAll('_', ' '),
      unit: text(attributes.units) === '1' ? undefined : text(attributes.units),
      datatype: type,
      is_auxiliary: auxiliary.has(name),
      width,
      height,
      steps: stepped.map(i => ({ name: dimensions[i].name, size: dimensions[i].size, ...axis_of(i) })),
      read: at => {
        const wanted = dimensions.map((_, i) => (i === x || i === y ? null : at[stepped.indexOf(i)] ?? 0));
        const [column, row] = [axis_of(x), axis_of(y)];
        // x to the right, y up (or down: depths)
        const reversed = values => values?.length > 1 && values[0] > values[values.length - 1];
        const from_right = reversed(column?.values);
        const down = goes_down(coordinates[y]?.attributes);
        const from_bottom = down ? reversed(row?.values) : !reversed(row?.values);
        const layout = { width, height, dx: x > y ? 1 : height, dy: x > y ? width : 1, start: 0 };
        if (from_right) {
          layout.start += (width - 1) * layout.dx;
          layout.dx *= -1;
        }
        if (from_bottom) {
          layout.start += (height - 1) * layout.dy;
          layout.dy *= -1;
        }
        const { source } = entry.slab(wanted);
        const raw = unsigned ? { at: i => unsigned(Number(ArrayBuffer.isView(source) ? source[i] : source.at(i))) } : source;
        const Output = type === 'float32' && scale === 1 && add === 0 ? Float32Array : Float64Array;
        const turned = (axis, backwards) => (axis ? { ...axis, values: backwards ? axis.values.slice().reverse() : axis.values } : undefined);
        const positions = positions_of().map(other => {
          const theirs = other.dimensions[0].name === dimensions[y].name;
          const flat = { ...layout, dx: Math.sign(layout.dx) * (theirs ? 1 : height), dy: Math.sign(layout.dy) * (theirs ? width : 1) };
          flat.start = (flat.dx < 0 ? -flat.dx * (width - 1) : 0) + (flat.dy < 0 ? -flat.dy * (height - 1) : 0);
          return { name: other.name, unit: text(other.attributes.units), values: plane_of(other.values(), {}, flat) };
        });
        return {
          data: plane_of(raw, { Output, missing, scale, add }, layout),
          grid: { from_right, from_bottom, x: turned(column, from_right), y: turned(row, from_bottom), ...(positions.length ? { positions } : {}) },
        };
      },
    });
  }
  // the results first: what changes with time or level, then what describes the grid (masks, elevations), then its coordinates
  const rank = ({ is_auxiliary, steps }) => (is_auxiliary ? 2 : steps.length ? 0 : 1);
  return variables.sort((a, b) => rank(a) - rank(b));
};
