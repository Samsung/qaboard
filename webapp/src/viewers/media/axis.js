// The values at which to label an axis of `width` pixels: about one per 110 px, round numbers. The timeline and the
// histograms' steps use the same.
export const axisTicks = (min, max, width) => {
  if (max <= min) return [min];
  const count = Math.max(1, Math.floor(width / 110));
  const raw = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= raw) ?? raw;
  // multiples of the step, without the rounding errors of 3 * 0.2 = 0.6000000000000001
  const error = 1e-9;
  const ticks = [];
  for (let i = Math.ceil(min / step - error); i <= max / step + error; i++) ticks.push(Number((i * step).toPrecision(12)));
  return ticks;
};
