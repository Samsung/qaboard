// The automatic colors of the layers of an image: each keeps the one of its name or set, unless a layer before it has one that looks the same.
// They depend on which layers the image has, never on which show: a layer keeps its color whatever people turn on, off or filter.
import { LABEL_COLORS } from '../media/media';

// Oklab, where distances are about those people see. null: not a hex color, we don't know
const channel = value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
const oklab = color => {
  const hex = /^#(?:([0-9a-f]{6})|([0-9a-f]{3}))/i.exec(color ?? '');
  if (!hex) return null;
  const digits = hex[1] ?? [...hex[2]].map(c => c + c).join('');
  const [r, g, b] = [0, 2, 4].map(i => channel(parseInt(digits.slice(i, i + 2), 16) / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
};
const palette = LABEL_COLORS.map(oklab);
// closer, thin lines of the two colors are hard to tell apart: orange and amber, two blues
const TOO_CLOSE = 0.115;
const distance = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]));

// wanted: { [key]: color }, in the order they choose. used: the colors that don't change. => { [key]: color }: the wanted one, else the one
// of the palette furthest from the others. With too many layers, colors come back: then the wanted one
export const distinct_colors = (wanted, used = []) => {
  const taken = used.map(oklab).filter(Boolean);
  const room = color => Math.min(Infinity, ...taken.map(other => distance(color, other)));
  return Object.fromEntries(Object.entries(wanted).map(([key, color]) => {
    const own = oklab(color);
    if (!own) return [key, color];
    let index = -1;
    if (room(own) < TOO_CLOSE) {
      const rooms = palette.map(room);
      const best = Math.max(...rooms);
      if (best > 0.02) index = rooms.indexOf(best);
    }
    taken.push(index === -1 ? own : palette[index]);
    return [key, index === -1 ? color : LABEL_COLORS[index]];
  }));
};
