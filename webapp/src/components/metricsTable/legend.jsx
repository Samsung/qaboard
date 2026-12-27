// The one-line legends of the metrics tables: what their cells' colors mean, in the colors of colors.js.
// Each says only what the table shows, e.g. nothing of blue cells when every metric has a target.
import { Fragment } from "react";

import { quality_cell, neutral_cell } from "./colors";
import { Legend } from "./styles";
import { has_tolerance } from "../../utils/tolerance";
import { has_target, is_direction_unknown } from "./columns";


// A few cells' colors, side by side, as the table draws them (light and dark themes)
const Swatches = ({ cells }) => <span className="swatches" aria-hidden>
  {cells.map((cell, i) => <span key={i} className={`swatch ${cell.className}`} style={cell.style}/>)}
</span>;

const red_to_green = [0.08, 0.5, 0.9].map(quality_cell);
const red_or_green = [0, 1].map(quality_cell);
const diff_scale = [0.08, 0.3, 0.5, 0.7, 0.9].map(quality_cell);
const blues = [0.1, 0.5, 1].map(neutral_cell);

const LegendLine = ({ items }) => {
  const shown = items.filter(Boolean);
  if (shown.length === 0) return null;
  return <Legend aria-label="What the colors mean">
    {shown.map(([key, swatches, text]) => <Fragment key={key}>
      <span className="item">{swatches && <Swatches cells={swatches}/>}<span>{text}</span></span>
    </Fragment>)}
  </Legend>;
};

// The Metrics table: metrics with a target are colored by how far values are from it (target_quality), the others
// in blue by how they rank among the new runs' (rankers)
// with_refs: whether the table has columns for the reference's runs, that say "=" for the same value as new's
export const KpiLegend = ({ metrics, rankers, with_refs, label_new }) => {
  const by_target = metrics.filter(m => has_target(m) && !is_direction_unknown(m));
  const pass_fail = by_target.length > 0 && by_target.every(m => m.target_passfail);
  const ranked = metrics.some(m => rankers[m.key]);
  return <LegendLine items={[
    by_target.length > 0 && (pass_fail
      ? ['target', red_or_green, 'Green meets the target, red misses it']
      : ['target', red_to_green, 'Vs its target: green beats it, yellow is close, red misses it; darker the further from it']),
    ranked && ['rank', blues, 'Blue: no target or direction, darker for larger values'],
    with_refs && ['same', null, `“=”: the same as ${label_new}`],
  ]}/>;
};

// The Metrics diff: changes vs the reference run, greener when better, redder when worse (improvement_quality),
// in blue when we don't know which way is better (change_strength)
export const DiffLegend = ({ metrics, label_ref }) => {
  const known = metrics.some(m => !is_direction_unknown(m));
  const unknown = metrics.some(is_direction_unknown);
  return <LegendLine items={[
    known && ['better', diff_scale, `Vs the matching ${label_ref} run: green better, red worse, yellow little change; darkest past ±10%`],
    unknown && ['changed', blues, 'Blue: no known direction, darker for larger changes'],
    metrics.some(has_tolerance) && ['tolerated', null, 'Gray: within the metric\'s tolerance'],
    ['same', null, '“=”: no change'],
  ]}/>;
};

// The Metrics table with a column per result (metric_cells in src/comparison/sides.js)
export const SidesLegend = ({ baseline_label }) => <LegendLine items={[
  ['best', null, <><strong>Bold</strong>: each run's best value</>],
  ['delta', null, <>Under values, their change vs {baseline_label}: <span className="better">green</span> is better, <span className="worse">red</span> worse (beyond the metric's tolerance, else 1%)</>],
]}/>;
