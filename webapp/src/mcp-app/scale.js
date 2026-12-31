// Axes of the app's charts
import { finite } from "./format";

// a range that isn't empty
export const spread = (lo, hi) => lo === hi ? [lo - (Math.abs(lo) * 0.05 || 1), hi + (Math.abs(hi) * 0.05 || 1)] : [lo, hi];

export function extent(lists) {
  let lo = Infinity, hi = -Infinity;
  for (const values of lists) for (const v of values) if (finite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  return lo <= hi ? [lo, hi] : null;
}

// Round values of a range: 1, 2 or 5 times a power of ten
export function ticks(lo, hi, count = 4) {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(n => n * power).find(s => s >= raw * 0.6);
  const found = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) found.push(Number((i * step).toPrecision(12)));
  return found;
}
// ... of a log scale: powers of ten, or round values when the range has less than two of them
export function logTicks(lo, hi) {
  const [a, b] = [Math.ceil(Math.log10(lo) - 1e-9), Math.floor(Math.log10(hi) + 1e-9)];
  if (b - a < 1) return ticks(lo, hi, 3).filter(v => v > 0);
  const every = Math.ceil((b - a + 1) / 5);
  const found = [];
  for (let p = a; p <= b; p += every) found.push(Number(`1e${p}`));
  return found;
}

// v => pixels, and back. Log scales: only for values above 0
export function scale([lo, hi], [from, to], log = false) {
  const f = log ? Math.log : v => v, back = log ? Math.exp : v => v;
  const [a, b] = [f(lo), f(hi)];
  const to_pixels = v => from + (f(v) - a) / (b - a || 1) * (to - from);
  to_pixels.invert = pixels => back(a + (pixels - from) / (to - from || 1) * (b - a));
  return to_pixels;
}

// Short, for an axis: 1200 => "1.2k"
export function tick(v) {
  const a = Math.abs(v);
  if (a >= 1e6 && a < 1e15) return `${Number((v / 1e6).toPrecision(4))}M`;
  if (a >= 1e4 && a < 1e6) return `${Number((v / 1e3).toPrecision(4))}k`;
  return a === 0 || (a >= 1e-4 && a < 1e4) ? String(Number(v.toPrecision(5))) : v.toExponential(2).replace(/\.?0+e/, "e");
}

// The index of the value of sorted `xs` nearest to x
export function nearest(xs, x) {
  let best = -1, distance = Infinity;
  for (let i = 0; i < xs.length; i++) if (finite(xs[i]) && Math.abs(xs[i] - x) < distance) { distance = Math.abs(xs[i] - x); best = i; }
  return best;
}

// The path of a line, broken where a value is missing. More points than pixels: each pixel keeps its lowest and highest
export function linePath(xs, ys, x, y) {
  let d = "", pen = false, column = null, low = null, high = null;
  const flush = () => {
    if (low === null) return;
    for (const [px, py] of low[2] <= high[2] ? (low === high ? [low] : [low, high]) : [high, low]) { d += `${pen ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`; pen = true; }
    low = high = null;
  };
  for (let i = 0; i < xs.length; i++) {
    const px = finite(xs[i]) ? x(xs[i]) : NaN, py = finite(ys[i]) ? y(ys[i]) : NaN;
    if (!finite(px) || !finite(py)) { flush(); pen = false; column = null; continue; }
    const at = Math.round(px * 2);
    if (at !== column) { flush(); column = at; }
    const point = [px, py, i];
    if (low === null || py > low[1]) low = point;
    if (high === null || py < high[1]) high = point;
  }
  flush();
  return d;
}
