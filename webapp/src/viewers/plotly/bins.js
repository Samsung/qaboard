// The bins of histograms, shared by the results compared: Plotly picks them for each figure, so side by side, or drawn as
// lines, the counts wouldn't be comparable. Like Plotly: from how spread the new run's values are, with round edges.
import { is_array, position_axis, type_of, values } from './figure';

const MAX_BINS = 500;
const round_size = size => {
  const power = 10 ** Math.floor(Math.log10(size));
  return power * [1, 2, 5, 10].find(step => step * power >= size * 0.999);
};

// => { dimension, start, end, size }, or null for what we leave to Plotly: dates, categories, sums...
export const share_bins = traces => {
  if (traces.length === 0 || traces.some(trace => type_of(trace) !== 'histogram' || trace.histfunc !== undefined && trace.histfunc !== 'count' || trace.cumulative?.enabled)) return null;
  const dimension = position_axis(traces[0]);
  if (traces.some(trace => position_axis(trace) !== dimension || !is_array(trace[dimension]))) return null;
  const [first] = traces;
  const wanted = first[`${dimension}bins`] ?? {};
  let [low, high, all_integers] = [Infinity, -Infinity, true];
  for (const trace of traces)
    for (const value of values(trace[dimension])) {
      if (value === null || value === undefined) continue;
      if (typeof value !== 'number') return null;
      if (!Number.isFinite(value)) continue;
      if (value < low) low = value;
      if (value > high) high = value;
      if (!Number.isInteger(value)) all_integers = false;
    }
  if (!(low < high)) return null;
  const list = values(first[dimension]).filter(Number.isFinite);
  const count = list.length;
  const mean = list.reduce((sum, v) => sum + v, 0) / (count || 1);
  const deviation = Math.sqrt(list.reduce((sum, v) => sum + (v - mean) ** 2, 0) / (count || 1));
  const nbins = first[`nbins${dimension}`];
  let size = wanted.size ?? round_size(nbins ? (high - low) / nbins : (2 * deviation / count ** 0.4) || (high - low) / 10);
  if (typeof size !== 'number' || !(size > 0)) return null;
  if (all_integers && wanted.size === undefined) size = Math.max(1, size);
  if ((high - low) / size > MAX_BINS) return null;
  // integers are in the middle of their bin
  const offset = all_integers && size === 1 ? 0.5 : 0;
  const start = typeof wanted.start === 'number' ? Math.min(wanted.start, wanted.start - Math.ceil((wanted.start - low) / size) * size) : Math.floor((low + offset) / size) * size - offset;
  return { dimension, start, size, end: start + (Math.floor((high - start) / size) + 1) * size };
};

// The histogram's bars: { centers, heights }
export const bin_values = (trace, { dimension, start, end, size }) => {
  const heights = Array.from({ length: Math.round((end - start) / size) }, () => 0);
  let total = 0;
  for (const value of values(trace[dimension])) {
    if (!Number.isFinite(value)) continue;
    const bin = Math.floor((value - start) / size + 1e-9);
    if (bin >= 0 && bin < heights.length) heights[bin] += 1;
    total += 1;
  }
  const norm = String(trace.histnorm ?? '');
  const scale = (norm.startsWith('percent') ? 100 / total : norm.startsWith('probability') ? 1 / total : 1) / (norm.endsWith('density') ? size : 1);
  // without the noise of additions: 0.30000000000000004
  return { centers: heights.map((_, i) => Number((start + (i + 0.5) * size).toPrecision(12))), heights: heights.map(count => count * scale) };
};
export const with_bins = (trace, { dimension, start, end, size }) => ({ ...trace, [`${dimension}bins`]: { start, end, size }, [`autobin${dimension}`]: false });
