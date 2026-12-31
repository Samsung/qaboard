// The map of a file: a curve that fills a square, so that bytes close in the file are close on the map (Hilbert's), or rows.
import { CLASSES } from './stats';

/** Hilbert's curve: where the cell d of a side x side square is. side: a power of 2 */
export const hilbert = (side, d) => {
  let x = 0, y = 0;
  for (let s = 1, t = d; s < side; s *= 2) {
    const rx = 1 & (t >> 1), ry = 1 & (t ^ rx);
    if (!ry) {
      if (rx) { x = s - 1 - x; y = s - 1 - y; }
      [x, y] = [y, x];
    }
    x += s * rx;
    y += s * ry;
    t >>= 2;
  }
  return [x, y];
};
/** The other way: which cell of the curve is at x, y */
export const hilbert_at = (side, x, y) => {
  let d = 0;
  for (let s = side / 2; s >= 1; s /= 2) {
    const rx = (x & s) > 0 ? 1 : 0, ry = (y & s) > 0 ? 1 : 0;
    d += s * s * ((3 * rx) ^ ry);
    if (!ry) {
      if (rx) { x = side - 1 - x; y = side - 1 - y; }
      [x, y] = [y, x];
    }
  }
  return d;
};

export const PALETTES = {
  light: { zero: [226, 229, 234], low: [35, 133, 81], text: [45, 114, 210], high: [200, 118, 25], ff: [28, 33, 39], unread: [250, 250, 252], same: [214, 219, 227], differs: [205, 66, 70] },
  dark: { zero: [56, 62, 71], low: [114, 202, 155], text: [76, 144, 240], high: [236, 154, 60], ff: [246, 247, 249], unread: [28, 33, 39], same: [64, 72, 84], differs: [250, 153, 156] },
};
const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));

/** The color of a block of the profile. lens: 'kind', 'entropy', 'value' or 'difference'. ramp: 256 colors */
export const block_color = (block, lens, palette, ramp) => {
  if (!block) return palette.unread;
  if (lens === 'kind') return palette[CLASSES[block.kind]];
  if (lens === 'difference') return block.differs ? mix(palette.same, palette.differs, 0.35 + 0.65 * Math.sqrt(block.differs)) : palette.same;
  const at = 3 * Math.round(lens === 'entropy' ? 255 * block.entropy : block.mean);
  return [ramp[at], ramp[at + 1], ramp[at + 2]];
};
