// How a metric's values spread, for the new results and the reference's
import { Fragment, useDeferredValue, useLayoutEffect, useRef, useState } from "react";
import { Colors } from "@blueprintjs/core";

import { logTickValues } from "./logTicks";
import { box_stats, linear_ticks, jittered_points, spaced_ticks } from "./boxPlots";
import { format } from "../../utils/numbers";
import { is_number } from "../../utils/types";
import { metric_formatter, is_direction_unknown } from "../metricFormat";

// The box plots fill their column: its width, without letting the plots widen it
const useWidth = () => {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => setWidth(Math.round(entries[0].contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
};

// Horizontal box plots, a lane per series, on the metric's axis
const lane_height = 16;
const box_half = 5;
const plot_top = 4;
const axis_height = 18;
// tick labels closer than this overlap ("1.25" next to "1.3")
const tick_gap = 56;

// Box plots of each series of values (the new and reference runs, or the inputs' tags), a lane each: the box spans the
// quartiles, with the median, the mean (dashed) and whiskers, over the values. Hovering a box gives its numbers.
// Not Plotly: loading it, and drawing every value of thousands of runs for each metric, took most of the time the commit
// page needed to show the Summary, and to update it when switching references or filtering runs.
// `colors`: CSS colors of the series, e.g. the side colors' `css` (src/design/sideColors.js). `show_labels`: names the lanes,
// when the table's header doesn't (tags)
export const BoxPlots = ({ series: series_, labels: labels_, colors: colors_, metric, show_labels = false }) => {
  const [ref, measured] = useWidth();
  // jsdom has no layout
  const width = Math.min(measured || 360, 960);
  // drawn after the rest of the Summary, that shows first, e.g. when the page loads or switches references.
  // The values change with their names and colors.
  const shown = useDeferredValue({ series: series_, labels: labels_, colors: colors_ }, null);
  const height = plot_top + series_.length * lane_height + axis_height;
  return <div ref={ref} style={{ position: 'relative', height }}>
    {shown !== null && <BoxPlotsSvg {...shown} metric={metric} width={width} show_labels={show_labels}/>}
  </div>;
};

const BoxPlotsSvg = ({ series, labels, colors, metric, width, show_labels }) => {
  const scaled = series.map(values => values.map(x => metric.scale * x).filter(Number.isFinite));
  const all = scaled.flat();
  if (all.length === 0) return null;
  const min = all.reduce((a, b) => Math.min(a, b));
  const max = all.reduce((a, b) => Math.max(a, b));
  // the values' range on each side of the target: red where runs miss it, green where they meet it
  const zones = [];
  if (has_target(metric)) {
    const target = metric.target * metric.scale;
    const [miss, meet] = metric.smaller_is_better ? [[target, max], [min, target]] : [[min, target], [target, max]];
    if (miss[0] < miss[1]) zones.push({ range: miss, fill: Colors.RED5, opacity: 0.16 });
    if (meet[0] < meet[1]) zones.push({ range: meet, fill: Colors.GREEN2, opacity: 0.1 });
  }
  const low = Math.min(min, ...zones.map(zone => zone.range[0]));
  const high = Math.max(max, ...zones.map(zone => zone.range[1]));

  // log scales can't show values ≤ 0
  const log = (metric.plot_scale || "log") === "log" && low > 0;
  const to_scale = log ? Math.log10 : v => v;
  // a margin around the values, also when they're all the same (in decades on a log scale)
  const pad = 0.05 * (to_scale(high) - to_scale(low)) || (log ? 0.05 : 0.1 * Math.abs(low)) || 1;
  const [left, right] = [to_scale(low) - pad, to_scale(high) + pad];
  const label_width = show_labels ? Math.min(140, 12 + 6.5 * Math.max(...labels.map(label => `${label}`.length))) : 0;
  const margin = { left: Math.max(20, label_width + 8), right: 20 };
  const plot_width = Math.max(width - margin.left - margin.right, 40);
  const x = v => margin.left + plot_width * (to_scale(v) - left) / (right - left);
  const axis = plot_top + scaled.length * lane_height;
  // values close together may have no round log tick on the axis: round linear values label it then
  const log_ticks = log ? (logTickValues([low, high]) ?? []).filter(tick => to_scale(tick) >= left && to_scale(tick) <= right) : [];
  // labels too close overlap ("52" over "50"): keep the first of them, from the left
  // a single tick doesn't give the scale: round linear values then too
  const ticks = spaced_ticks(log_ticks.length > 1 ? log_ticks : linear_ticks(low, high), v => -x(v), tick_gap);
  const number = v => `${metric_formatter(v, metric)}${metric.suffix ?? ''}`;

  return <svg width={width} height={axis + axis_height} role="img" aria-label={`Box plots of ${metric.label}`}
    style={{ position: 'absolute', left: 0, top: 0, overflow: 'visible' }}>
    {zones.map(({ range: [from, to], fill, opacity }) =>
      <rect key={fill} x={x(from)} width={x(to) - x(from)} y={plot_top} height={axis - plot_top} fill={fill} opacity={opacity}/>
    )}
    <g fill="var(--qa-text-muted)" stroke="var(--qa-border)" fontSize={11}>
      <line x1={margin.left} x2={margin.left + plot_width} y1={axis} y2={axis}/>
      {ticks.map(tick => <Fragment key={tick}>
        <line x1={x(tick)} x2={x(tick)} y1={axis} y2={axis + 3}/>
        <text className="tick" x={x(tick)} y={axis + 4} stroke="none" textAnchor="middle" dominantBaseline="hanging">{format(tick)}</text>
      </Fragment>)}
      {show_labels && scaled.map((_, i) =>
        <text key={i} x={margin.left - 8} y={plot_top + (i + 0.5) * lane_height} stroke="none" fill="var(--qa-text-secondary)"
          textAnchor="end" dominantBaseline="central">{labels[i]}</text>
      )}
    </g>
    {scaled.map((values, i) => {
      if (values.length === 0) return null;
      const { q1, median, q3, lower, upper, mean } = box_stats(values);
      const center = plot_top + (i + 0.5) * lane_height;
      const [top, bottom] = [center - box_half, center + box_half];
      return <g key={i} style={{ fill: colors[i], stroke: colors[i] }} strokeWidth={1.5}>
        <title>{[
          `${labels[i]}: ${values.length} run${values.length === 1 ? '' : 's'}`,
          `median ${number(median)}, mean ${number(mean)}`,
          `quartiles ${number(q1)} to ${number(q3)}`,
          `whiskers ${number(lower)} to ${number(upper)}`,
        ].join('\n')}</title>
        <g stroke="none" fillOpacity={0.45}>
          {jittered_points(values, center, 2 * box_half, x).map(([cy, cx], k) => <circle key={k} cx={cx} cy={cy} r={2.5}/>)}
        </g>
        <rect x={x(q1)} width={x(q3) - x(q1)} y={top} height={2 * box_half} fillOpacity={0.25}/>
        <path fill="none" d={`M${x(median)},${top}V${bottom}`
          + `M${x(q3)},${center}H${x(upper)}M${x(upper)},${center - 3}V${center + 3}`
          + `M${x(q1)},${center}H${x(lower)}M${x(lower)},${center - 3}V${center + 3}`}/>
        <path fill="none" strokeWidth={1} strokeDasharray="3 2" d={`M${x(mean)},${top}V${bottom}`}/>
      </g>;
    })}
  </svg>;
};

export const has_target = m => is_number(m.target) && !is_direction_unknown(m);
