// Slices of a volume (see nifti.js), their colors, the outlines of a label map, and what the viewer says about them.
// No DOM here: the canvases are drawn in pane.js.
import { rgb } from 'd3-color';
import { interpolateInferno, interpolateTurbo, interpolateViridis } from 'd3-scale-chromatic';

// The three slices through a point, named by the axes they show. axis: the one they cut; u, v: the axes drawn to the
// right and down, as indices of x y z
export const PLANES = {
  xy: { name: 'XY', axis: 2, u: 0, v: 1 },
  xz: { name: 'XZ', axis: 1, u: 0, v: 2 },
  yz: { name: 'YZ', axis: 0, u: 1, v: 2 },
};
export const AXES = ['x', 'y', 'z'];

export const COLORMAPS = {
  gray: { label: 'Gray', interpolate: t => rgb(255 * t, 255 * t, 255 * t) },
  inverted: { label: 'Inverted gray', interpolate: t => rgb(255 * (1 - t), 255 * (1 - t), 255 * (1 - t)) },
  viridis: { label: 'Viridis', interpolate: interpolateViridis },
  inferno: { label: 'Inferno', interpolate: interpolateInferno },
  turbo: { label: 'Turbo', interpolate: interpolateTurbo },
};
const luts = {};
// 256 colors of a colormap, r g b
export const lut_of = name => {
  const key = COLORMAPS[name] ? name : 'gray';
  if (!luts[key]) {
    const table = new Uint8Array(256 * 3);
    for (let k = 0; k < 256; k++) {
      const c = rgb(COLORMAPS[key].interpolate(k / 255));
      table.set([c.r, c.g, c.b], 3 * k);
    }
    luts[key] = table;
  }
  return luts[key];
};
export const gradient_css = name => {
  const { interpolate } = COLORMAPS[name] ?? COLORMAPS.gray;
  return `linear-gradient(to right, ${Array.from({ length: 11 }, (_, k) => rgb(interpolate(k / 10)).formatHex()).join(', ')})`;
};

// One color per label, that reads on gray images. No green: it's the ground truth's. Labels cycle through them.
const LABEL_COLORS = ['#ff8a1f', '#ffd43b', '#f0489a', '#22c9e0', '#ef4444', '#f9a8d4', '#fdba74', '#7dd3fc', '#c084fc', '#facc15']
  .map(hex => { const c = rgb(hex); return [c.r, c.g, c.b]; });
export const label_rgb = label => LABEL_COLORS[(((label - 1) % LABEL_COLORS.length) + LABEL_COLORS.length) % LABEL_COLORS.length];
export const label_css = label => `rgb(${label_rgb(label).join(', ')})`;

// What people call a label: names is { 1: 'Lesion', 2: 'Liver' }, else its number
export const label_name = (names, label) => {
  const name = names && typeof names === 'object' ? names[label] : undefined;
  return typeof name === 'string' && name.trim() ? name : String(label);
};

const strides_of = ({ dims }) => [1, dims[0], dims[0] * dims[1]];
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
// The slice of `plane` at `position` (x y z, voxels): its size and where its voxels are in the data
const slice_of = (volume, plane, position) => {
  const { axis, u, v } = PLANES[plane];
  const strides = strides_of(volume);
  const index = clamp(Math.round(position[axis]), 0, volume.dims[axis] - 1);
  return { width: volume.dims[u], height: volume.dims[v], start: index * strides[axis], du: strides[u], dv: strides[v], index };
};

// The slice's colors, r g b a: values from window[0] to window[1] through the colormap, clamped. NaN is transparent.
export const render_slice = (volume, plane, position, window, lut, out) => {
  const { width, height, start, du, dv } = slice_of(volume, plane, position);
  const { data, slope, inter } = volume;
  const rgba = out ?? new Uint8ClampedArray(4 * width * height);
  const span = window[1] - window[0] || 1;
  // (raw * slope + inter - low) / span * 255
  const a = 255 * slope / span;
  const b = 255 * (inter - window[0]) / span;
  let o = 0;
  for (let j = 0; j < height; j++) {
    let i = start + j * dv;
    for (let k = 0; k < width; k++, i += du, o += 4) {
      const t = data[i] * a + b;
      if (t !== t) {
        rgba[o + 3] = 0;
        continue;
      }
      const c = 3 * (t < 0 ? 0 : t > 255 ? 255 : t | 0);
      rgba[o] = lut[c];
      rgba[o + 1] = lut[c + 1];
      rgba[o + 2] = lut[c + 2];
      rgba[o + 3] = 255;
    }
  }
  return rgba;
};

// A label map's slice, r g b a: each label in its color, the background (0) transparent
export const render_labels = (labels, plane, position, out) => {
  const { width, height, start, du, dv } = slice_of(labels, plane, position);
  const { data } = labels;
  const rgba = out ?? new Uint8ClampedArray(4 * width * height);
  let o = 0;
  for (let j = 0; j < height; j++) {
    let i = start + j * dv;
    for (let k = 0; k < width; k++, i += du, o += 4) {
      const label = data[i];
      if (!label) {
        rgba[o + 3] = 0;
        continue;
      }
      const color = label_rgb(label);
      rgba[o] = color[0];
      rgba[o + 1] = color[1];
      rgba[o + 2] = color[2];
      rgba[o + 3] = 255;
    }
  }
  return rgba;
};

// The outlines of a label map's slice: the edges between voxels with different labels, and around the slice.
// -> Map(label -> [u0, v0, u1, v1, ...]) in voxels, a voxel (k, j) covering [k, k+1] x [j, j+1]. Edges between two
// labels are the smaller label's.
export const contours = (labels, plane, position) => {
  const { width, height, start, du, dv } = slice_of(labels, plane, position);
  const { data } = labels;
  const result = new Map();
  const add = (label, u0, v0, u1, v1) => {
    let segments = result.get(label);
    if (!segments) result.set(label, segments = []);
    // horizontal runs of one label are one segment
    const n = segments.length;
    if (v0 === v1 && n && segments[n - 1] === v0 && segments[n - 3] === v0 && segments[n - 2] === u0) segments[n - 2] = u1;
    else segments.push(u0, v0, u1, v1);
  };
  const owner = (a, b) => (!a ? b : !b ? a : Math.min(a, b));
  for (let j = 0; j <= height; j++) {
    const row = start + j * dv;
    for (let k = 0; k < width; k++) {
      const below = j < height ? data[row + k * du] : 0;
      const above = j > 0 ? data[row - dv + k * du] : 0;
      if (below !== above) add(owner(below, above), k, j, k + 1, j);
    }
  }
  for (let j = 0; j < height; j++) {
    const row = start + j * dv;
    for (let k = 0; k <= width; k++) {
      const right = k < width ? data[row + k * du] : 0;
      const left = k > 0 ? data[row + (k - 1) * du] : 0;
      if (right !== left) add(owner(right, left), k, j, k, j + 1);
    }
  }
  return result;
};

const inside = (volume, [x, y, z]) => x >= 0 && y >= 0 && z >= 0 && x < volume.dims[0] && y < volume.dims[1] && z < volume.dims[2];
// The value of the voxel at x y z, undefined outside of the volume
export const value_at = (volume, position) => {
  if (!volume || !inside(volume, position)) return undefined;
  const [x, y, z] = position;
  return volume.data[x + volume.dims[0] * (y + volume.dims[1] * z)] * (volume.slope ?? 1) + (volume.inter ?? 0);
};

// How a slice is drawn in a pane of width x height pixels: a voxel at (u, v) of the slice is drawn at
// (left + u * scale_u, top + v * scale_v). zoom 1 fits the slice in the pane; center: the voxel (x y z) in the
// middle of the pane. Voxels keep their shape: the header's spacing is their size.
export const pane_transform = (volume, plane, { width, height }, { zoom = 1, center } = {}) => {
  const { u, v } = PLANES[plane];
  const { dims, spacing } = volume;
  const fit = Math.min(width / (dims[u] * spacing[u]), height / (dims[v] * spacing[v]));
  const scale_u = fit * zoom * spacing[u];
  const scale_v = fit * zoom * spacing[v];
  const middle = center ?? dims.map(n => (n - 1) / 2);
  return {
    scale_u,
    scale_v,
    left: width / 2 - (middle[u] + 0.5) * scale_u,
    top: height / 2 - (middle[v] + 0.5) * scale_v,
  };
};

// The voxel under a point of the pane, as [u, v] of the slice, not rounded
export const pane_to_slice = (transform, x, y) => [(x - transform.left) / transform.scale_u, (y - transform.top) / transform.scale_v];

export const clamp_position = (volume, position) => position.map((p, i) => clamp(Math.round(p), 0, volume.dims[i] - 1));

// The window by default, and the values' range: the 1st and 99th percentiles of a sample of the voxels, so that a few
// outliers don't wash out the image; min and max of all of them.
export const intensity_stats = (volume, { sample = 500_000 } = {}) => {
  const { data, slope, inter } = volume;
  let min = Infinity;
  let max = -Infinity;
  for (let i = 0; i < data.length; i++) {
    const v = data[i];
    if (v < min && v !== -Infinity) min = v;
    if (v > max && v !== Infinity) max = v;
  }
  if (min > max) return { min: 0, max: 1, window: [0, 1] };
  const every = Math.max(1, Math.floor(data.length / sample));
  const picked = new Float64Array(Math.ceil(data.length / every));
  let n = 0;
  for (let i = 0; i < data.length; i += every) {
    const v = data[i];
    if (v === v && v !== Infinity && v !== -Infinity) picked[n++] = v;
  }
  const sorted = picked.subarray(0, n).sort();
  const at = q => sorted[Math.min(n - 1, Math.max(0, Math.round(q * (n - 1))))];
  const scaled = v => v * slope + inter;
  let range = [scaled(min), scaled(max)];
  let window = n ? [scaled(at(0.01)), scaled(at(0.99))] : range;
  if (slope < 0) [range, window] = [range.reverse(), window.reverse()];
  // e.g. a volume that is mostly background: the percentiles are the same value
  if (!(window[1] > window[0])) window = range[1] > range[0] ? range : [range[0] - 0.5, range[0] + 0.5];
  return { min: range[0], max: range[1], window };
};

// Label maps as integers, in the smallest array: floats and scaled values are rounded
export const as_labels = volume => {
  const { data, slope, inter } = volume;
  let min = Infinity;
  let max = -Infinity;
  const scaled = slope !== 1 || inter !== 0;
  const is_float = data instanceof Float32Array || data instanceof Float64Array;
  if (!scaled && !is_float) return { ...volume, slope: 1, inter: 0 };
  for (let i = 0; i < data.length; i++) {
    const v = Math.round(data[i] * slope + inter);
    if (v < min) min = v;
    if (v > max) max = v;
  }
  const array = min >= 0 && max < 256 ? Uint8Array : min >= 0 && max < 65536 ? Uint16Array : Int32Array;
  const labels = new array(data.length);
  for (let i = 0; i < data.length; i++) labels[i] = Math.round(data[i] * slope + inter) || 0;
  return { ...volume, data: labels, slope: 1, inter: 0, datatype: `${volume.datatype}, as integers` };
};

// The labels of a label map: [{ label, count, center: [x, y, z] }], by label. Maps with more labels than `most` are
// something else (an image given as a label map): we count the first ones, and say there are more.
export const label_stats = (labels, { most = 1000 } = {}) => {
  const { data, dims: [nx, ny, nz] } = labels;
  const found = new Map();
  let more = false;
  let i = 0;
  for (let z = 0; z < nz; z++)
    for (let y = 0; y < ny; y++)
      for (let x = 0; x < nx; x++, i++) {
        const label = data[i];
        if (!label) continue;
        let stats = found.get(label);
        if (!stats) {
          if (found.size >= most) {
            more = true;
            continue;
          }
          found.set(label, stats = { label, count: 0, sum: [0, 0, 0] });
        }
        stats.count++;
        stats.sum[0] += x;
        stats.sum[1] += y;
        stats.sum[2] += z;
      }
  return {
    labels: [...found.values()].sort((a, b) => a.label - b.label).map(({ label, count, sum }) => ({ label, count, center: sum.map(s => Math.round(s / count)) })),
    more,
  };
};

// 3 significant digits, without exponents for everyday values
export const format_value = value => {
  if (value === undefined || value === null) return '';
  if (value !== value) return 'NaN';
  if (!Number.isFinite(value)) return value > 0 ? '∞' : '-∞';
  if (Number.isInteger(value) && Math.abs(value) < 1e6) return String(value);
  const magnitude = Math.abs(value);
  if (magnitude !== 0 && (magnitude < 1e-3 || magnitude >= 1e6)) return value.toExponential(2);
  return String(parseFloat(value.toPrecision(3)));
};

// "1.25 mm³", "3.4 cm³": what `count` voxels take
export const format_size = (count, { spacing, unit }) => {
  const size = count * spacing[0] * spacing[1] * spacing[2];
  return `${size >= 1000 ? Math.round(size).toLocaleString('en') : format_value(size)} ${unit || 'mm'}³`;
};
