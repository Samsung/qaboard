// The values axis of the histograms of image values: linear, or log. Their bins are the same on the server
// (histogram_edges in backend/backend/image_analysis.py), which computes them for QA-Board; this is for apps that
// give only getPixels, and to draw them.
//
// The log scale is log10(1 + v / c): 0 has a place, and integers (c = 1) have one bin each for the small values.
// For other values, c is the max / 10^LOG_DECADES. It doesn't show negative values.

export const HISTOGRAM_BINS = 512;
// integers: one bin per value when there are at most so many
export const MAX_INTEGER_BINS = 1024;
export const LOG_DECADES = 4;

// The edges of the bins from lo to hi (included): { edges, c } (c: the log scale's constant), or null without log scale
export const histogramEdges = (lo, hi, integers, log = false, bins = HISTOGRAM_BINS) => {
  let top = integers ? hi + 1 : hi;
  if (!(top > lo)) top = lo + 1;
  if (!log) {
    if (integers && top - lo <= MAX_INTEGER_BINS) return { edges: Float64Array.from({ length: top - lo + 1 }, (_, k) => lo + k), c: null };
    return { edges: Float64Array.from({ length: bins + 1 }, (_, k) => k === bins ? top : lo + k * (top - lo) / bins), c: null };
  }
  if (lo < 0) return null;
  const c = integers ? 1 : top / 10 ** LOG_DECADES;
  const t0 = Math.log10(1 + lo / c);
  const t1 = Math.log10(1 + top / c);
  let edges = Array.from({ length: bins + 1 }, (_, k) => c * (10 ** (t0 + k * (t1 - t0) / bins) - 1));
  if (integers) edges = [...new Set(edges.map(Math.round))];
  edges[0] = lo;
  edges[edges.length - 1] = top;
  return { edges: Float64Array.from(edges), c };
};

// The bin of a value: the last edge at or below it, within the bins
export const binOf = (edges, v) => {
  let lo = 0;
  let hi = edges.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (edges[mid] <= v) lo = mid;
    else hi = mid;
  }
  return lo;
};

// Counts of sorted values in bins
export const countSorted = (sorted, edges) => {
  const counts = new Float64Array(edges.length - 1);
  let k = 0;
  for (let i = 0; i < sorted.length; i++) {
    const v = sorted[i];
    while (k < counts.length - 1 && v >= edges[k + 1]) k++;
    counts[k]++;
  }
  return counts;
};

// Where values are on the axis: { lo, hi, at(v) in 0..1, valueAt(fraction), log, c }
export const axisOf = ({ edges, c }) => {
  const lo = edges[0];
  const hi = edges[edges.length - 1];
  const t = c ? v => Math.log10(1 + Math.max(0, v) / c) : v => v;
  const t_lo = t(lo);
  const span = t(hi) - t_lo || 1;
  return {
    lo,
    hi,
    log: !!c,
    c,
    at: v => (t(v) - t_lo) / span,
    valueAt: fraction => {
      const u = t_lo + fraction * span;
      return c ? c * (10 ** u - 1) : u;
    },
  };
};

// The labelled values of a log axis: 0, then 1, 10, 100… (or 2 and 5 between them, with room), within lo..hi
export const logTicks = (lo, hi, c, room = 8) => {
  const ticks = lo <= 0 ? [0] : [];
  const first = Math.floor(Math.log10(Math.max(c, lo > 0 ? lo : c)));
  const decades = [];
  for (let e = first; 10 ** e <= hi; e++) decades.push(e);
  const steps = decades.length * 3 <= room ? [1, 2, 5] : [1];
  for (const e of decades)
    for (const m of steps) {
      const v = Number((m * 10 ** e).toPrecision(6));
      if (v >= lo && v <= hi && v > 0) ticks.push(v);
    }
  // too many decades: every other one
  return ticks.length > room ? ticks.filter((v, i) => i === 0 || i % 2 === 0) : ticks;
};
