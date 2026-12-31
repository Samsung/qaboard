// The scale of a metadata key's range on the Inputs page (Metadata.jsx): linear, or log for positive numbers spanning
// decades (iso 100-6400, exposures 1/8000-30 s, lux), whose linear histogram bunches on the left.
// The server sends `log_histogram` for those keys (backend/backend/inputs/catalog.py, METADATA_LOG_RATIO): without it, linear.

// Names of keys that are usually better on a log scale: camera settings and physical quantities
export const log_names = /iso|gain|expo|exp_?time|shutter|lux|illum|lumin|integration|duration|bytes|size|distance|freq/i;

export const can_log = facet => facet?.type === 'number' && facet.min > 0 && facet.max > facet.min && (facet.log_histogram?.length ?? 0) > 0;

const counts = bins => (bins ?? []).reduce((n, b) => n + b.count, 0);

// The scale without a choice: log when the key's name says so, its values span 3 decades, or 2 and most inputs are in
// the first tenth of the linear histogram.
export const guess_scale = facet => {
  if (!can_log(facet)) return 'linear';
  const ratio = facet.max / facet.min;
  if (ratio >= 1000 || log_names.test(facet.key)) return 'log';
  const bins = facet.histogram ?? [];
  const total = counts(bins);
  const first = counts(bins.slice(0, Math.max(1, Math.ceil(bins.length / 10))));
  return ratio >= 100 && total > 0 && first / total >= 0.5 ? 'log' : 'linear';
};

// The step of a linear slider over [min, max]: 1 for integers, else a round tenth to thousandth of the span
export const step_of = facet => {
  if (facet.integers) return 1;
  const span = facet.max - facet.min;
  return span > 0 ? 10 ** Math.floor(Math.log10(span / 100)) : 1;
};
export const round_to = (x, step) => step >= 1 ? Math.round(x / step) * step : Number(x.toFixed(Math.max(0, -Math.floor(Math.log10(step)))));
// A value on a log slider: 3 significant digits (1/3 s => 0.333), integers for keys of integers
export const nice = (x, integers) => integers ? Math.max(1, Math.round(x)) : Number(x.toPrecision(3));

// Positions of the log slider: 0 to SLIDER_STEPS
export const SLIDER_STEPS = 1000;

// {kind, min, max, step, histogram, to_position(value), to_value(position)}: what the slider and histogram need.
// Positions are values for a linear scale; for a log scale, 0 to SLIDER_STEPS, evenly spaced in log(value).
export const scale_of = (facet, scale) => {
  if (scale === 'log' && can_log(facet)) {
    const lo = Math.log(facet.min), hi = Math.log(facet.max);
    return {
      kind: 'log', min: 0, max: SLIDER_STEPS, step: 1, histogram: facet.log_histogram,
      to_position: value => value <= facet.min ? 0 : value >= facet.max ? SLIDER_STEPS : Math.round(((Math.log(value) - lo) / (hi - lo)) * SLIDER_STEPS),
      // the ends are the extent itself: no filter
      to_value: position => position <= 0 ? facet.min : position >= SLIDER_STEPS ? facet.max
        : Math.min(facet.max, Math.max(facet.min, nice(Math.exp(lo + (position / SLIDER_STEPS) * (hi - lo)), facet.integers))),
    };
  }
  const step = step_of(facet);
  return {
    kind: 'linear', min: facet.min, max: facet.max, step, histogram: facet.histogram,
    to_position: value => value,
    to_value: position => round_to(position, step),
  };
};

// The range a histogram bin filters: its bounds, inclusive. Integers: one bin per integer is [n, n]; a wider bin of
// integers keeps the integers in it.
export const bin_range = (facet, bin, last) => {
  if (!facet.integers) return { min: bin.start, max: bin.end };
  if (bin.end - bin.start === 1) return { min: bin.start, max: bin.start };
  const min = Math.ceil(bin.start), max = last ? Math.floor(bin.end) : Math.ceil(bin.end) - 1;
  return min <= max ? { min, max } : { min: bin.start, max: bin.end };
};
