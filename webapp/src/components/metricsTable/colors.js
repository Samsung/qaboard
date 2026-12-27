// How the metrics tables color their cells. The legends under the tables (legend.jsx) say it in words, and show
// these colors: change one, check the other.
import { interpolateRdYlGn, interpolateBlues } from "d3-scale-chromatic";


// Cells colored by quality (App.css .heat-cell): in the light theme, light colors with dark text; in the dark theme,
// the same hues tinted onto the card, so that the table doesn't glare.
// quality: from 0 (red, as bad as it gets) to 1 (green), 0.5 is yellow. Clamped: the extremes are too dark to read.
// The tint's strength goes from 0 (neutral, yellow) to 1 (as good or bad as it gets)
export const quality_cell = quality_ => {
  const quality = Math.max(Math.min(quality_, 0.9), 0.08);
  return {
    className: 'heat-cell',
    style: { '--heat': interpolateRdYlGn(quality), '--heat-strength': Math.abs(2 * quality - 1).toFixed(2) },
  };
};

// For metrics without a target, or that don't say which way is better: a neutral hue, from 0 (light) to 1 (strong)
export const neutral_cell = strength => ({
  className: 'heat-cell',
  style: { '--heat': interpolateBlues(0.06 + 0.44 * strength), '--heat-strength': strength.toFixed(2) },
});

// The Metrics table's cells, for metrics with a target and a known direction: by how far a value is from the target,
// relative to it. Yellow at the target, greener the more it beats it, redder the more it misses it, as dark as it gets
// at 80% from it. Pass/fail targets (target_passfail): green or red.
export const target_quality = (metric, value) => {
  if (metric.target_passfail)
    return Number(metric.smaller_is_better ? value <= metric.target : value >= metric.target);
  // from a target of 0 (nothing lost, no rule broken), how far doesn't say much. Exactly 0 meets it, and is often the
  // best there is: green, not yellow
  if (metric.target === 0)
    return value === 0 ? 0.75 : Number(metric.smaller_is_better ? value < 0 : value > 0);
  // to the target's magnitude: targets can be negative
  const delta_relative = (metric.target - value) / Math.abs(metric.target);
  return metric.smaller_is_better ? 0.5 + delta_relative / 2 : 0.5 - delta_relative / 2;
};

// The Metrics diff's cells: how much a run improved vs its reference run. Changes of a few % are common: yellow for
// none, then greener (better) or redder (worse), as dark as it gets from about ±10%
export const improvement_quality = (delta_relative, smaller_is_better) => {
  const improvement = smaller_is_better ? -delta_relative : delta_relative;
  return 0.5 + 0.5 * Math.tanh(improvement / 0.1);
};

// The Metrics diff's cells, for metrics that don't say which way is better: how much the metric changed, from 0 to 1,
// like the colors of improvements
export const change_strength = delta_relative => Math.min(Math.abs(Math.tanh(delta_relative / 0.1)), 1);
