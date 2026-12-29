// Where the values of a plane are: the coordinates of its columns and rows, and whether two planes are on the same grid.
// We subtract two planes only when they are: a difference of values taken at different places looks like a result.
//
// A plane's `grid` is, by what the file says:
//   {}                                        nothing: columns and rows, from the first one
//   { x: axis, y: axis }                      a coordinate per column and per row. axis: { name, unit?, values }
//   { x, y, positions: [{ name, unit?, values }] }   a coordinate per value too (curvilinear grids: ocean models...)
//   { affine: [a, b, c, d, e, f], crs?, unit? }      x = a * column + b * row + c, y = d * column + e * row + f, at the
//                                             values' centers (GeoTIFF)
//   { wcs, rows }                             the header's WCS, of a FITS image of that many rows (wcs.js)
// from_right, from_bottom: the first column of the file is on the right of the screen, its first row at the bottom.
// `steps`: where it is along the other dimensions: [{ name, unit?, index, value? }]
import { sky_position } from './wcs';

// 5 significant digits, enough to tell neighbors apart; no exponents for everyday values
export const format_value = (value, digits = 5) => {
  if (value === null || value === undefined) return '';
  if (value !== value) return 'missing';
  if (!Number.isFinite(value)) return value > 0 ? '∞' : '−∞';
  const magnitude = Math.abs(value);
  const text = magnitude !== 0 && (magnitude < 1e-3 || magnitude >= 1e7) ? value.toExponential(digits - 1).replace(/\.?0+e/, 'e').replace('e+', 'e')
    : Number.isInteger(value) ? String(value)
    : String(parseFloat(value.toPrecision(Math.max(digits, Math.ceil(Math.log10(magnitude + 1))))));
  return text.replace('-', '−').replace('e-', 'e−');
};
// A tick of a scale: as many digits as tell the ticks apart
export const format_tick = (value, span) => (span > 0 ? format_value(Math.abs(value) < span / 1000 ? 0 : value, Math.max(2, Math.ceil(Math.log10(Math.abs(value) / span + 1)) + 2)) : format_value(value));
export const format_signed = (value, digits) => `${value > 0 ? '+' : ''}${format_value(value, digits)}`;

// "3.2 K", "16°E"
const DEGREES = { degrees_east: '°E', degree_east: '°E', degrees_north: '°N', degree_north: '°N', degrees: '°', degree: '°', deg: '°', '°': '°' };
export const with_unit = (text, unit) => (!unit ? text : DEGREES[unit] ? `${text}${DEGREES[unit]}` : `${text} ${unit}`);

// "hours since 2024-01-01 00:00" => ms since 1970, for the usual calendar, else null
const TIME_UNITS = { second: 1e3, sec: 1e3, s: 1e3, minute: 6e4, min: 6e4, hour: 36e5, hr: 36e5, h: 36e5, day: 864e5, d: 864e5 };
export const parse_time = (value, unit, calendar = 'standard') => {
  const match = /^(\w+?)s?\s+since\s+(-?\d{1,4})-(\d{1,2})-(\d{1,2})(?:[T\s]+(\d{1,2}):(\d{1,2})(?::(\d{1,2})(?:\.\d*)?)?)?\s*(?:Z|UTC|\+?0?0:?00)?$/i.exec(unit?.trim() ?? '');
  const step = match && (TIME_UNITS[match[1].toLowerCase()] ?? (match[1] === '' ? TIME_UNITS.s : undefined));
  if (!step || !['standard', 'gregorian', 'proleptic_gregorian'].includes(calendar ?? 'standard')) return null;
  const [year, month, day, hour = 0, minute = 0, second = 0] = match.slice(2).map(n => (n === undefined ? undefined : Number(n)));
  // before 1583 the calendars differ
  if (year < 1583) return null;
  const time = Date.UTC(year, month - 1, day, hour, minute, second) + value * step;
  return Number.isFinite(time) && Math.abs(time) < 8e15 ? time : null;
};
export const format_step = ({ value, unit, calendar, index }) => {
  if (value === undefined || value === null) return String(index);
  const time = parse_time(value, unit, calendar);
  if (time !== null) return new Date(time).toISOString().replace('T', ' ').replace(/(:00)?\.000Z$/, '');
  return with_unit(format_value(value), unit);
};

// The column and row people know a value by: their indices in the file. x, y: from the top left of the screen
export const file_index = ({ width, height, grid }, x, y) => [grid?.from_right ? width - 1 - x : x, grid?.from_bottom ? height - 1 - y : y];

// The coordinates of the value at column x, row y: [{ name, text }]
export const position_at = (grid, x, y) => {
  if (grid?.affine) {
    const [a, b, c, d, e, f] = grid.affine;
    return [
      { name: grid.geographic ? 'lon' : 'x', text: with_unit(format_value(a * x + b * y + c, 8), grid.unit) },
      { name: grid.geographic ? 'lat' : 'y', text: with_unit(format_value(d * x + e * y + f, 8), grid.unit) },
    ];
  }
  // FITS files start from the bottom
  if (grid?.wcs) return sky_position(grid.wcs, x, grid.rows - 1 - y)
    .map(({ name, value, unit }) => ({ name, text: with_unit(format_value(value, 8), unit) }));
  return [[grid?.x, x], [grid?.y, y]].filter(([axis]) => axis?.values).map(([axis, i]) => (
    { name: axis.name, text: format_step({ value: axis.values[i], unit: axis.unit, calendar: axis.calendar }) }
  ));
};


// --- The same grid? ---

// Coordinates written with other types (float32, float64) are the same: up to a thousandth of the grid's step
const TOLERANCE = 1e-3;
const close_values = (a, b) => {
  if (a.length !== b.length) return false;
  const step = a.length > 1 ? Math.abs(a[a.length - 1] - a[0]) / (a.length - 1) : Math.abs(a[0]) * 1e-3;
  const tolerance = Math.max(step * TOLERANCE, Number.MIN_VALUE);
  for (let i = 0; i < a.length; i++) if (!(Math.abs(a[i] - b[i]) <= tolerance) && !(a[i] !== a[i] && b[i] !== b[i])) return false;
  return true;
};

const UNITS = { degrees_c: '°c', degc: '°c', celsius: '°c', deg_c: '°c', c: '°c', kelvin: 'k', degk: 'k', degrees_north: '°', degrees_east: '°', degree_north: '°', degree_east: '°', degrees: '°', degree: '°', deg: '°', meters: 'm', metre: 'm', metres: 'm', meter: 'm', '1': '', dimensionless: '' };
const same_unit = (a, b) => {
  const normal = unit => {
    const text = String(unit ?? '').trim().toLowerCase();
    return UNITS[text] ?? text.replaceAll('**', '^').replace(/\s*\/\s*/g, '/');
  };
  return normal(a) === normal(b);
};

const names = ({ first, second }) => [first ?? 'new', second ?? 'reference'];
const axis_range = axis => `${format_value(axis.values[0])} to ${format_value(axis.values[axis.values.length - 1])}`;

// Why `first - second` would be wrong, as a sentence for people, or null when they can be subtracted. first, second:
// { width, height, unit, grid, steps }
export const why_not_subtract = (first, second, labels = {}) => {
  const [a, b] = names(labels);
  if (first.width !== second.width || first.height !== second.height)
    return `They don't have the same shape: ${first.width} × ${first.height} for ${a}, ${second.width} × ${second.height} for ${b}`;
  if (first.unit && second.unit && !same_unit(first.unit, second.unit))
    return `They don't have the same unit: ${first.unit} for ${a}, ${second.unit} for ${b}`;
  const [g, h] = [first.grid ?? {}, second.grid ?? {}];
  const kind = grid => (grid.affine ? 'affine' : grid.wcs ? 'wcs' : grid.x?.values || grid.y?.values || grid.positions ? 'axes' : null);
  if (kind(g) !== kind(h)) {
    if (kind(g) && kind(h)) return `Their coordinates aren't written the same way: we can't tell if they are on the same grid`;
    return `Only ${kind(g) ? a : b} says where its values are: we can't tell if they are on the same grid`;
  }
  if (g.affine) {
    if (g.crs !== h.crs) return `They don't have the same coordinate system: ${g.crs ?? 'none'} for ${a}, ${h.crs ?? 'none'} for ${b}`;
    // the corners are at the same places
    const corners = [[0, 0], [first.width - 1, 0], [0, first.height - 1]];
    const at = ([p, q, r], [x, y]) => p * x + q * y + r;
    const size = Math.max(...[0, 1, 3, 4].map(i => Math.abs(g.affine[i])));
    const moved = Math.max(...corners.flatMap(corner => [0, 3].map(i => Math.abs(at(g.affine.slice(i, i + 3), corner) - at(h.affine.slice(i, i + 3), corner)))));
    if (!(moved <= size * TOLERANCE * 10)) return `They aren't on the same grid: up to ${format_value(moved / size, 3)} pixels apart`;
  }
  if (g.wcs) {
    const cards = new Set([...Object.keys(g.wcs), ...Object.keys(h.wcs)]);
    for (const card of cards) {
      const [x, y] = [g.wcs[card], h.wcs[card]];
      if (typeof x === 'number' && typeof y === 'number' ? Math.abs(x - y) > 1e-9 * Math.max(1, Math.abs(x)) : x !== y)
        return `Their headers don't put them at the same place: ${card} is ${x ?? 'missing'} for ${a}, ${y ?? 'missing'} for ${b}`;
    }
  }
  for (const key of ['x', 'y']) {
    const [p, q] = [g[key], h[key]];
    if (!p?.values && !q?.values) continue;
    if (!p?.values || !q?.values) return `Only ${p?.values ? a : b} has the coordinates of its ${key === 'x' ? 'columns' : 'rows'}: we can't tell if they are on the same grid`;
    if (p.unit && q.unit && !same_unit(p.unit, q.unit)) return `Their ${p.name} isn't in the same unit: ${p.unit} for ${a}, ${q.unit} for ${b}`;
    if (!close_values(p.values, q.values)) return `They aren't on the same grid: ${p.name} is ${axis_range(p)} for ${a}, ${axis_range(q)} for ${b}${axis_range(p) === axis_range(q) ? ', with other steps between' : ''}`;
  }
  if (g.positions || h.positions) {
    const same = (g.positions ?? []).length === (h.positions ?? []).length
      && g.positions.every((p, i) => p.name === h.positions[i].name && close_values(p.values, h.positions[i].values));
    if (!same) return "They aren't on the same grid: the coordinates of their values differ";
  }
  for (const [i, step] of (first.steps ?? []).entries()) {
    const other = second.steps?.[i];
    if (!other || (step.value ?? null) === null || (other.value ?? null) === null) {
      if (!other || step.index !== other.index) return `They aren't at the same ${step.name}`;
      if ((step.value ?? null) !== (other.value ?? null)) return `Only ${(step.value ?? null) !== null ? a : b} has the coordinates of ${step.name}: we can't tell if it's the same`;
      continue;
    }
    if (!same_step(step, other)) return `They aren't at the same ${step.name}: ${format_step(step)} for ${a}, ${format_step(other)} for ${b}`;
  }
  return null;
};

// The same place along another dimension: times are compared as times, whatever they count from
export const same_step = (a, b) => {
  const [t, u] = [parse_time(a.value, a.unit, a.calendar), parse_time(b.value, b.unit, b.calendar)];
  if (t !== null && u !== null) return Math.abs(t - u) < 1;
  if (a.unit && b.unit && !same_unit(a.unit, b.unit)) return false;
  return Math.abs(a.value - b.value) <= 1e-6 * Math.max(Math.abs(a.value), Math.abs(b.value));
};
