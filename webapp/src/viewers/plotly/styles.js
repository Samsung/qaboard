// How the results on the same plot are told apart: a color says which curve it is, how it's drawn says whose it is. The
// new run's are solid, the references' dashed and washed out. Colors as Plotly writes them.
import { color as parse, lab } from 'd3-color';

// one per reference, in the order of their tabs
export const DASHES = ['dash', 'dot', 'dashdot', 'longdash', 'longdashdot'];
// for the markers of the references after the first, when the figure doesn't pick its own
export const SYMBOLS = [undefined, 'diamond', 'square', 'triangle-up', 'cross'];

// past the figure's own colors, rather than using the first ones again: readable on the light and dark themes
export const EXTRA_COLORS = ['#00a396', '#d1980b', '#9752fe', '#db2c6f', '#147eb3', '#946638', '#62d96b', '#eb6847', '#7961db', '#738091'];

export const is_color = value => typeof value === 'string' && parse(value) !== null;
export const is_opaque = value => is_color(value) && parse(value).opacity === 1;
export const is_dark_color = value => is_color(value) && lab(parse(value)).l < 40;

// A color closer to the background, as it would look washed out. Mixed rather than transparent: a dashed line
// that crosses another one or itself doesn't get darker spots. What isn't a color stays as it is.
export const wash = (value, amount, background = '#ffffff') => {
  const from = typeof value === 'string' ? parse(value) : null;
  if (!from) return value;
  const [a, b] = [lab(from), lab(parse(background) ?? parse('#ffffff'))];
  const mix = (u, v) => (Number.isFinite(u) ? u : 0) * (1 - amount) + (Number.isFinite(v) ? v : 0) * amount;
  const mixed = lab(mix(a.l, b.l), mix(a.a, b.a), mix(a.b, b.b), from.opacity).rgb().clamp();
  return from.opacity < 1 ? mixed.formatRgb() : mixed.formatHex();
};

export const with_alpha = (value, alpha) => {
  const color = typeof value === 'string' ? parse(value)?.rgb() : null;
  if (!color) return value;
  color.opacity = alpha;
  return color.formatRgb();
};

// Too close to tell which is which on thin lines
export const similar = (a, b) => {
  const [from, to] = [is_color(a) ? lab(parse(a)) : null, is_color(b) ? lab(parse(b)) : null];
  if (!from || !to) return false;
  return Math.hypot(from.l - to.l, (from.a || 0) - (to.a || 0), (from.b || 0) - (to.b || 0)) < 20;
};

// "circle" -> "circle-open", 1 -> 101
const OPEN_3D = new Set(['circle', 'diamond', 'square']);
export const open_symbol = (symbol, is_3d) => {
  if (Array.isArray(symbol)) return symbol.map(s => open_symbol(s, is_3d));
  if (typeof symbol === 'number') return symbol < 100 ? symbol + 100 : symbol;
  const name = symbol ?? 'circle';
  if (typeof name !== 'string' || name.includes('open')) return symbol;
  if (is_3d) return OPEN_3D.has(name) ? `${name}-open` : symbol;
  return name.endsWith('-dot') ? name.replace(/-dot$/, '-open-dot') : `${name}-open`;
};
