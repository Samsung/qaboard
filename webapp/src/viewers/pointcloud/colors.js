// How points are colored: by a value (height, intensity, a distance) through a colormap, by label, by normal, or with
// the file's colors. Writes Uint8Array r g b, 3 bytes per point, which the viewer gives the GPU as they are.
import { rgb } from 'd3-color';
import { interpolateTurbo, interpolateViridis, schemeSet3, schemeTableau10 } from 'd3-scale-chromatic';

export const COLORMAPS = {
  viridis: { label: 'Viridis', interpolate: interpolateViridis },
  turbo: { label: 'Turbo', interpolate: interpolateTurbo },
};

const luts = {};
// 256 colors of a colormap, r g b
export const lut_of = name => {
  if (!luts[name]) {
    const { interpolate } = COLORMAPS[name] ?? COLORMAPS.viridis;
    const table = new Uint8Array(256 * 3);
    for (let k = 0; k < 256; k++) {
      const c = rgb(interpolate(k / 255));
      table.set([c.r, c.g, c.b], 3 * k);
    }
    luts[name] = table;
  }
  return luts[name];
};

// For a colorbar
export const gradient_css = name => {
  const { interpolate } = COLORMAPS[name] ?? COLORMAPS.viridis;
  return `linear-gradient(to right, ${Array.from({ length: 11 }, (_, k) => interpolate(k / 10)).join(', ')})`;
};

// Points without a value (NaN, e.g. no intensity) are gray
const MISSING = 128;

// The range of values to color: from the `low` to the `high` quantile, so that a few outliers don't wash out the
// colors. sources: [{ values, stride, offset, add }]: values[offset + i * stride] + add. From a sample of the values.
export const value_range = (sources, { low = 0.01, high = 0.99, sample = 200_000 } = {}) => {
  const total = sources.reduce((sum, { values, stride = 1, offset = 0 }) => sum + Math.floor((values.length - offset + stride - 1) / stride), 0);
  if (!total) return null;
  const every = Math.max(1, Math.floor(total / sample));
  const picked = [];
  for (const { values, stride = 1, offset = 0, add = 0 } of sources) {
    for (let i = offset; i < values.length; i += stride * every) {
      const v = values[i] + add;
      if (Number.isFinite(v)) picked.push(v);
    }
  }
  if (!picked.length) return null;
  const sorted = Float64Array.from(picked).sort();
  const at = q => sorted[Math.min(sorted.length - 1, Math.max(0, Math.round(q * (sorted.length - 1))))];
  let [min, max] = [low === 0 ? sorted[0] : at(low), high === 1 ? sorted[sorted.length - 1] : at(high)];
  if (min === max) [min, max] = [min - 0.5, max + 0.5];
  return [min, max];
};

// Colors values[offset + i * stride] + add, for i < count, from min to max through the colormap (clamped)
export const color_values = ({ values, stride = 1, offset = 0, add = 0, count, range: [min, max], lut, out = new Uint8Array(3 * count) }) => {
  const scale = 255 / (max - min || 1);
  for (let i = 0; i < count; i++) {
    const v = values[offset + i * stride] + add;
    if (v !== v) {
      out[3 * i] = out[3 * i + 1] = out[3 * i + 2] = MISSING;
      continue;
    }
    let k = ((v - min) * scale) | 0;
    k = k < 0 ? 0 : k > 255 ? 255 : k;
    out[3 * i] = lut[3 * k];
    out[3 * i + 1] = lut[3 * k + 1];
    out[3 * i + 2] = lut[3 * k + 2];
  }
  return out;
};

// Normals as colors: x y z from -1..1 to r g b
export const color_normals = (normals, out = new Uint8Array(normals.length)) => {
  for (let i = 0; i < normals.length; i++) {
    const v = normals[i];
    out[i] = v === v ? Math.max(0, Math.min(255, Math.round((v + 1) * 127.5))) : MISSING;
  }
  return out;
};

// Labels: a color per value, the same for every cloud and every run (label 3 is always the same color)
const PALETTE = [...schemeTableau10, ...schemeSet3].map(css => rgb(css));
export const label_color = label => {
  const k = ((Math.round(label) % PALETTE.length) + PALETTE.length) % PALETTE.length;
  return PALETTE[k];
};
export const label_css = label => label_color(label).formatHex();
export const color_labels = (labels, out = new Uint8Array(3 * labels.length)) => {
  let previous = NaN;
  let c = PALETTE[0];
  for (let i = 0; i < labels.length; i++) {
    const label = labels[i];
    if (label !== previous) {
      c = label === label ? label_color(label) : { r: MISSING, g: MISSING, b: MISSING };
      previous = label;
    }
    out[3 * i] = c.r;
    out[3 * i + 1] = c.g;
    out[3 * i + 2] = c.b;
  }
  return out;
};

// The labels of clouds, the most common first: [{ label, count }]
export const label_counts = arrays => {
  const counts = new Map();
  for (const labels of arrays) {
    for (let i = 0; i < labels.length; i++) counts.set(labels[i], (counts.get(labels[i]) ?? 0) + 1);
  }
  return [...counts].map(([label, count]) => ({ label, count })).sort((a, b) => b.count - a.count || a.label - b.label);
};

// A step for grids and scale bars: 1, 2 or 5 times a power of 10, about `extent / divisions`
export const nice_step = (extent, divisions = 10) => {
  if (!(extent > 0)) return 1;
  const raw = extent / divisions;
  const power = 10 ** Math.floor(Math.log10(raw));
  const m = raw / power;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * power;
};

// Numbers for legends: 3 significant digits, no exponent for usual ranges
export const format_value = v => {
  if (!Number.isFinite(v)) return String(v);
  const a = Math.abs(v);
  if (a !== 0 && (a < 1e-3 || a >= 1e6)) return v.toExponential(2);
  return String(Number(v.toPrecision(3)));
};
