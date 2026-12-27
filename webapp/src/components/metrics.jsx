import { Fragment, memo, useDeferredValue, useLayoutEffect, useMemo, useRef, useState } from "react";
import styled from "styled-components";

import {
  Classes,
  Tag,
  Button,
  Intent,
  MenuItem,
  Colors,
  CompoundTag,
  Tooltip,
  Icon,
  SegmentedControl,
  HTMLSelect,
  Switch,
} from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { logTickValues } from "./logTicks";
import { box_stats, linear_ticks, jittered_points, spaced_ticks } from "./boxPlots";
import { RunBadge, badge_text } from "./tags";
import { AddedMetricMark } from "./AddedMetricMark";
import { format, plotly_palette, match_query, metric_info } from "../utils";
import {
  summary_outputs, metric_values, summary_stats, summary_aggregation, pass_rate, mixed_parameters, metric_changes, is_number, is_same_value,
  diff_cell, change_direction, reads_as_percent, is_absolute, misses_target, compared_values, aggregation_name, AGGREGATIONS,
} from "../utils/compare";
import { useLabels, useSiteConfig } from "../hooks";
import { format_fixed, unshown_changes } from "./metricsTable/stats";
import { delta_words, several_shown } from "../comparison/sides";
import { common_aggregation, summary_cells, summary_sides, uncounted_runs, unmatched_runs } from "../comparison/summary";
import { SideLabel } from "./SideLabel";
import { NonIdealState } from "./states";
import { Callout } from "./headings";
import { chosen_metrics, key_metrics, shown_metric_keys } from "../keyMetrics";



const metric_formatter = (value, metric) => {
  if (isNaN(value)) {
    return value
  }
  // 3 significant digits by default
  return format(value, {precision: metric?.precision ?? 3})
}
// A metric's value as cards and tables show it: scaled, with the metric's precision, or the `decimals` of its column
// so that numbers line up, and its unit unless `unit` is false
const format_metric = (value, metric, { decimals, unit = true } = {}) => {
  const scaled = value * (metric.scale ?? 1);
  const text = decimals === undefined ? metric_formatter(scaled, metric) : format_fixed(scaled, decimals, v => metric_formatter(v, metric));
  return unit ? `${text}${metric.suffix ?? ''}` : text;
};
// A change in the metric's unit: "-1.8 dB". Percentages change by points: "+5% (+80%)" would be two different things.
export const signed = text => text.startsWith('-') ? text : `+${text}`;
export const delta_text = (delta, metric) => {
  const percentage = metric.suffix?.trim() === '%';
  return signed(format_metric(delta, metric, { unit: !percentage })) + (percentage ? ' pts' : '');
};
// A metric's tolerance: "2%" of the reference's value, "0.05 dB". In percentages, points: "0.5%" would be relative
const tolerance_text = metric => {
  if (typeof metric.tolerance === 'string' && !Number.isFinite(Number(metric.tolerance))) return metric.tolerance;
  const is_percentage = metric.suffix?.trim() === '%';
  return format_metric(Number(metric.tolerance), metric, { unit: !is_percentage }) + (is_percentage ? ' pts' : '');
};
const percent_formatter = new Intl.NumberFormat("en-US", {
  style: "decimal",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0
});

// Next to a value, where the change in percent says nothing ("+520,481%"): what it changed from
const from_text = (value_ref, metric, options) => `from ${format_metric(value_ref, metric, options)}`;

// For metrics that don't say which way is better, e.g. those that were not declared
const direction_unknown = "QA-Board doesn't know if higher or lower values are better: it shows changes in neutral colors.";
const is_direction_unknown = metric => metric.smaller_is_better === null;
// In a sentence, for tooltips. A guess says how to correct it
export const better_when = metric => `${metric.smaller_is_better ? 'Lower' : 'Higher'} is better${metric.direction_guessed
  ? ": QA-Board guesses it from the metric's name. If it's wrong, say it in your code or on the project's Quality page." : '.'}`;

// `hint`: how the view shows the metric
const MetricHeader = ({short_label, label, description, condensed=false, suffix, show_suffix=false, smaller_is_better, hint}) => {
    return <Tooltip content={<span>
      <strong>{label}</strong> {description}
      {smaller_is_better === null && <><br/>{direction_unknown}</>}
      {hint && <><br/>{hint}</>}
    </span>}>
          <>
            {condensed ? short_label: label}
            {show_suffix && `${label}${!!suffix ? ` [${suffix}]` : ''}`}
          </>
    </Tooltip>
}

// `added_metrics`: the run's metrics that scripts added after it ran (normalize_output)
const MetricTag = ({ metrics_new, metrics_ref, metric_info, added_metrics }) => {
  if (metric_info.key === 'is_failed')
    return <span/>;
  const value = metrics_new[metric_info.key]
  const value_tooltip = <span>{!isNaN(value) ? `${metric_info.scale * value}${metric_info.suffix}` : JSON.stringify(value)}</span>
  const value_component = isNaN(value) ? <RunBadge badge={value}/> : <Tooltip content={value_tooltip}>
    <>{metric_formatter(metric_info.scale * value, metric_info)}{metric_info.suffix}</>
  </Tooltip>

  // compare tag
  let compare_tag = <span/>;
  const value_ref = metrics_ref?.[metric_info.key];
  if (is_number(value) && is_number(value_ref)) {
    if (value_ref !== value) {
      const change = diff_cell(value, value_ref, metric_info);
      const text = is_absolute(metric_info) ? delta_text(change.delta, metric_info)
        : reads_as_percent(change.delta_relative) ? format_delta(change.delta_relative) : from_text(value_ref, metric_info);
      const title = `vs the reference run${change.tolerated ? `, within the tolerance of ${tolerance_text(metric_info)}` : ''}`;
      compare_tag = <Tag round minimal intent={change_intent(change, metric_info)} htmlTitle={title}>{text}</Tag>;
    }
  } else if (value_ref && !is_same_value(value, value_ref)) {
    // strings, badges... changed: we can't say by how much, nor if it's for the better
    compare_tag = <Tag round minimal htmlTitle="The reference run's value">was {badge_text(value_ref)}</Tag>;
  }

  // Colors are for what needs a look: a metric that misses its target is red, one that meets it stays neutral (it's
  // the expected case, and most metrics are in it). How it changed vs the reference has its own colors, in compare_tag.
  const { key: _key, ...metric_info_rest } = metric_info;
  return <CompoundTag
    style={{margin: '3px', paddingTop: "0px", paddingBottom: "0px"}}
    minimal
    intent={misses_target(value, metric_info) ? Intent.DANGER : null}
    leftContent={<MetricHeader condensed {...metric_info_rest}/>}
  >
    {value_component}
    <AddedMetricMark added={added_metrics?.[metric_info.key]} metric={metric_info}/>
    {compare_tag}
  </CompoundTag>;
};


// null: the run could not compute it, e.g. NaN
const has_value = (metrics, key) => metrics[key] !== undefined && metrics[key] !== null;

// The metrics run cards show: those the project chose, else the run's first few, declared or not
const card_metric_keys = (metrics, metrics_new) => shown_metric_keys(metrics, new Set(Object.keys(metrics_new).filter(key => has_value(metrics_new, key))), 6);

// The run's metrics, with how they changed vs the reference run's
const MetricsTags = memo(({ metrics_new, metrics_ref, available_metrics = {}, selected_metrics, added_metrics }) => {
  const keys = selected_metrics ?? card_metric_keys({ available_metrics }, metrics_new);
  return keys
    .filter(key => has_value(metrics_new, key))
    .map(key =>
      <MetricTag key={key}
        metrics_new={metrics_new}
        metrics_ref={metrics_ref}
        metric_info={metric_info(available_metrics, key)}
        added_metrics={added_metrics}
      />
    );
});




// The Summary: a table with a row per metric, so that many metrics can be scanned. The number that matters first
// (new's average, or the metric's `aggregation`) and its change, then the reference's, the target, and the runs'
// distribution, each in its column.
const SummaryTable = styled.table`
  width: 100%;
  border-collapse: collapse;
  margin-top: 12px;
  font-variant-numeric: tabular-nums;
  & th, & td {
    padding: 4px 10px;
    vertical-align: middle;
    text-align: left;
    white-space: nowrap;
  }
  & thead th {
    padding-top: 0;
    padding-bottom: 6px;
    font-size: 12px;
    font-weight: 600;
    color: var(--qa-text-muted);
    border-bottom: 1px solid var(--qa-border);
  }
  & tbody tr { border-bottom: 1px solid var(--qa-border-subtle); }
  & tbody tr:last-child { border-bottom: none; }
  & tbody tr:hover { background: var(--qa-hover); }
  & .number { text-align: right; }
  & th.metric-name {
    max-width: 200px;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 14px;
    font-weight: 600;
    color: var(--qa-text);
  }
  & td.new .value { font-size: 16px; font-weight: 600; color: var(--qa-text); }
  & td.reference .value { color: var(--qa-text-secondary); }
  & td .aggregation { margin-left: 6px; font-size: 12px; color: var(--qa-text-muted); }
  & td.change { padding-left: 0; }
  & td.target { font-size: 13px; color: var(--qa-text-muted); }
  & td.target .misses { color: var(--qa-text-danger); font-weight: 600; }
  & td.target .other { display: block; max-width: 240px; overflow: hidden; text-overflow: ellipsis; font-size: 12px; }
  & td.target .${Classes.ICON} { margin-right: 4px; vertical-align: -1px; }
  & td.plots { width: 100%; padding-top: 2px; padding-bottom: 2px; }
`;

// Phones: the table scrolls sideways in its box, rather than widening the page
const SummaryScroll = styled.div`
  overflow-x: auto;
  @media (max-width: 640px) {
    contain: inline-size;
  }
`;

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
// `colors`: CSS colors of the series, e.g. the side colors' `css` (src/sideColors.js). `show_labels`: names the lanes,
// when the table's header doesn't (tags)
const BoxPlots = ({ series: series_, labels: labels_, colors: colors_, metric, show_labels = false }) => {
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

const has_target = m => is_number(m.target) && !is_direction_unknown(m);
// e.g. "≥ 32 dB"
const target_words = m => `${m.smaller_is_better ? '≤' : '≥'} ${format_metric(m.target, m)}`;
// e.g. "80% of new's runs meet the target (≤ 10ms)"
const success_words = (success_frac, side, m) =>
  `${percent_formatter.format(100 * success_frac)}% of ${side}'s runs meet the target (${target_words(m)})`;
// e.g. "all 8 meet", "3 of 8 miss"
const success_count = (success_frac, count) => {
  const met = Math.round(success_frac * count);
  if (met === count) return count === 1 ? 'meets' : `all ${count} meet`;
  if (met === 0) return count === 1 ? 'misses' : `all ${count} miss`;
  return `${count - met} of ${count} miss`;
};
const capitalized = text => text.charAt(0).toUpperCase() + text.slice(1);

// Quiet when the runs meet the target, the expected case; in red with how many miss it otherwise.
// The reference's under it, unless both sides meet it.
const TargetStatus = ({ metric: m, new_pc_good, new_count, ref_pc_good, ref_count, sides }) => {
  const misses = new_pc_good < 1;
  const shows_reference = ref_pc_good !== null && (misses || ref_pc_good < 1);
  return <Tooltip content={<span>
    {success_words(new_pc_good, sides.new, m)}
    {ref_pc_good !== null && <><br/>{success_words(ref_pc_good, sides.reference, m)}</>}
  </span>}>
    <span>
      {misses
        ? <span className="misses"><Icon icon="warning-sign" size={12}/>{capitalized(success_count(new_pc_good, new_count))}</span>
        : <><Icon icon="tick" size={12}/>{capitalized(success_count(new_pc_good, new_count))}</>}
      {' '}{target_words(m)}
      {shows_reference && <span className="other">{sides.reference}: {success_count(ref_pc_good, ref_count)}</span>}
    </span>
  </Tooltip>;
};


const tags_breakdown = outputs => {
  const tags = {};
  const outputs_by_tag = {};
  outputs.forEach(output => {
    (output.test_input_metadata?.tags ?? []).forEach(tag => {
      tags[tag] = (tags[tag] ?? 0) + 1;
      (outputs_by_tag[tag] ??= []).push(output);
    });
  });
  return { tags, outputs_by_tag };
};

const no_runs = { outputs: {}, filtered: { outputs: [] } };

// The metrics picked, or null when the project didn't choose any that the runs have
const configured_summary = (selected_metrics, metrics, used_metrics) => {
  if (selected_metrics) return selected_metrics.map(m => m.key);
  // key metrics are the project's: the runs of some batches don't have them all
  if (!metrics?.has_key_metrics && Array.isArray(metrics?.summary_metrics) && metrics.summary_metrics.length > 0) return metrics.summary_metrics;
  const chosen = chosen_metrics(metrics).filter(key => used_metrics?.has(key));
  return chosen.length > 0 ? chosen : null;
};
const max_automatic_summary = 8;
const automatic_summary = (metrics, summary, used_metrics) => {
  const changes = metric_changes(summary, used_metrics ?? [], metrics?.available_metrics);
  return key_metrics(metrics, { used: new Set(changes.keys()), changes }).slice(0, max_automatic_summary);
};

// labels: what the commit page calls the new and reference results, and their colors (useComparison().labels)
// sides: the results shown (useComparison().sides). With 2 references or more, a row per result instead of a row per metric
// counts_all, onCountsAll(bool): count all the runs, not only those matched (comparison/summary.js)
// count_failed, onCountFailed(bool): count the runs that failed too. undefined: as the project's owners said (metrics.count_failed_runs)
// aggregation, onAggregation(name or undefined): how to make one number of the runs', instead of what each metric's definition says
const MetricsSummary = ({ new_batch, ref_batch, breakdown_by_tag, metrics, selected_metrics: selected_metrics_, labels: labels_, sides, counts_all: counts_all_ = false, onCountsAll, count_failed: count_failed_, onCountFailed, aggregation: aggregation_, onAggregation }) => {
  const counts_all = counts_all_ && !!onCountsAll;
  const count_failed = count_failed_ ?? metrics?.count_failed_runs === true;
  const forced_aggregation = onAggregation && AGGREGATIONS.includes(aggregation_) ? aggregation_ : undefined;
  const labels = useLabels(labels_);
  const { available_metrics = {} } = metrics ?? {};
  const used_metrics = new_batch?.used_metrics;

  // The same runs as GET /api/v1/commit/<sha>/compare, see utils/compare.js
  const summary = useMemo(
    () => summary_outputs(new_batch?.filtered ? new_batch : no_runs, ref_batch?.filtered ? ref_batch : no_runs, { count_failed }),
    [new_batch, ref_batch, count_failed],
  );
  const { outputs_new, outputs_ref, failed_new, failed_ref } = summary;
  const several = useMemo(
    () => several_shown(sides) && !breakdown_by_tag ? summary_sides(sides, outputs_new, ref_batch, { counts_all, count_failed, new_batch }) : null,
    [sides, breakdown_by_tag, outputs_new, ref_batch, counts_all, count_failed, new_batch],
  );
  const unmatched = useMemo(
    () => breakdown_by_tag || several ? [] : unmatched_runs(ref_batch, [...outputs_ref, ...failed_ref], uncounted_runs(new_batch, outputs_new), new_batch?.reference_of),
    [breakdown_by_tag, several, ref_batch, outputs_ref, failed_ref, new_batch, outputs_new],
  );
  const others = useMemo(() => unmatched.filter(run => count_failed || !run.is_failed), [unmatched, count_failed]);
  // the reference's runs in the numbers. Which metrics show doesn't depend on it: rows stay when people switch
  const counted_ref = useMemo(() => counts_all ? [...outputs_ref, ...others] : outputs_ref, [counts_all, outputs_ref, others]);
  const not_matched = several
    ? several.filter(side => side.nb_others > 0).map(side => ({ label: side.label, count: side.nb_others }))
    : others.length > 0 ? [{ label: labels.reference, count: others.length }] : [];
  // the averages are over the new runs that have a run in the reference: input by input
  const nb_new_alone = breakdown_by_tag || several || outputs_ref.length === 0 ? 0 : outputs_new.filter((output, i) => !summary.refs[i] && !ref_batch.outputs[output.reference_id]?.is_failed).length;
  // By default we show the metrics we were given, or the project's: its summary metrics, else those it chose elsewhere.
  // Else the first ones (keyMetrics.js), and among those as important, those that changed the most vs the reference.
  const configured_keys = configured_summary(selected_metrics_, metrics, used_metrics);
  const is_automatic = configured_keys === null;
  const changed_keys = useMemo(() => {
    if (!is_automatic) return [];
    // rows stay when people count the failed runs, unless there are no others
    const worked = count_failed && failed_new.length < outputs_new.length ? summary_outputs(new_batch, ref_batch?.filtered ? ref_batch : no_runs) : summary;
    return automatic_summary(metrics, worked, used_metrics);
  }, [is_automatic, count_failed, failed_new, outputs_new, new_batch, ref_batch, summary, metrics, used_metrics]);
  const default_keys = is_automatic ? changed_keys : configured_keys;
  // Users can change the selection, until the configuration changes: not when runs finish or are filtered.
  const default_signature = is_automatic ? '(automatic)' : configured_keys.join('\n');
  const [user_selection, setUserSelection] = useState(null);
  const selected_keys = user_selection?.default_signature === default_signature ? user_selection.keys : default_keys;
  const defined_metrics = selected_keys.map(k => metric_info(available_metrics, k));
  const selected_metrics = forced_aggregation ? defined_metrics.map(m => ({ ...m, aggregation: forced_aggregation })) : defined_metrics;
  const setSelectedKeys = keys => setUserSelection({ default_signature, keys });
  // Metrics not shown whose runs changed, as the Metrics Diff counts them: e.g. the runtime, worse in a few runs
  const shown_signature = selected_keys.join('\n');
  const hidden_changes = useMemo(() => {
    if (breakdown_by_tag || !ref_batch?.outputs) return [];
    const shown = new Set(shown_signature.split('\n'));
    const hidden = Object.keys(available_metrics)
      .filter(k => !shown.has(k) && used_metrics?.has(k) && new_batch?.metrics_with_refs?.has(k))
      .map(k => metric_info(available_metrics, k));
    if (hidden.length === 0) return [];
    if (several) return hidden_changes_of(several, hidden);
    return unshown_changes(outputs_new, summary.refs, hidden);
  }, [breakdown_by_tag, ref_batch, shown_signature, available_metrics, used_metrics, new_batch, outputs_new, summary, several]);
  const { tags, outputs_by_tag } = useMemo(
    () => breakdown_by_tag ? tags_breakdown(outputs_new) : { tags: {}, outputs_by_tag: {} },
    [breakdown_by_tag, outputs_new],
  );

  if (new_batch === null) return <span />;

  const batch_data = new_batch.data || {};
  const has_runs = new_batch.filtered?.outputs?.length > 0;
  const is_filtered = Object.keys(new_batch.outputs ?? {}).length > (new_batch.filtered?.outputs?.length ?? 0);
  // the failed runs that sent one of these metrics: the others can't be in the numbers
  const has_metrics = run => selected_metrics.some(({ key }) => is_number(run.metrics?.[key]));
  const failed = (several?.map(({ label, failed }) => ({ label, runs: failed }))
    ?? [{ label: labels.new, runs: failed_new }, { label: labels.reference, runs: breakdown_by_tag ? [] : counts_all ? [...failed_ref, ...unmatched.filter(run => run.is_failed)] : failed_ref }])
    .map(({ label, runs }) => ({ label, count: runs.filter(has_metrics).length }))
    .filter(({ count }) => count > 0);
  const failed_runs = failed.length > 0 && <FailedRuns failed={failed} counts={count_failed} onChange={onCountFailed}/>;
  const no_runs_state = outputs_new.length === 0 && (failed_new.length > 0
    ? <NonIdealState icon="error" title="All the finished runs failed" description="The summary is over the runs that succeed.">{failed_runs}</NonIdealState>
    : <NonIdealState
      icon={is_filtered && !has_runs ? "filter" : "inbox"}
      title={is_filtered && !has_runs ? "No finished run matches the filter" : "No finished run to summarize yet"}
      description={has_runs ? "The summary appears once runs finish." : undefined}
    />);
  // the header says what the numbers are ("new average"), unless metrics have different ones: then each says its own
  const aggregations = [...new Set(selected_metrics
    .map(m => [m, metric_values(outputs_new, m.key)])
    .filter(([, values]) => values.length > 0)
    .map(([m]) => summary_aggregation(m)))];
  const aggregation = aggregations.length === 1 ? aggregations[0] : null;
  const number_title = side => aggregation ? `The ${aggregation_name(aggregation)} of ${side}'s runs` : `Over ${side}'s runs`;
  // the same columns on every row. Broken down by tag, the reference isn't shown
  const columns = {
    reference: !breakdown_by_tag && counted_ref.length > 0,
    target: selected_metrics.some(has_target),
    aggregation: aggregation === null,
  };
  return (
    <div>
      {/* only the runs we aggregate: e.g. not after filtering on one configuration */}
      {!!several && <MixedParameters sides={several}/>}
      {(!several && !batch_data.optimization && mixed_parameters(outputs_new).length > 0) && (
        <Callout intent={Intent.WARNING}>
          The aggregation below contains all runs, possibly with tuning <strong>parameters mixed together.</strong>
        </Callout>
      )}
      <MetricSelect available_metrics={available_metrics} used_metrics={new_batch.used_metrics} selected={selected_keys} onChange={setSelectedKeys}/>
      <br/>
      {breakdown_by_tag &&
        Object.entries(tags).map(([tag, count], idx) =>
          <Tag style={{ margin: '5px', background: plotly_palette(idx) }} key={tag}>
            {count} @{tag}
          </Tag>
        )}
      {no_runs_state}
      {!no_runs_state && is_automatic && default_keys.length === 0 && selected_metrics.length === 0 && <NoSummaryMetrics/>}
      {!no_runs_state && is_automatic && default_keys.length > 0 && selected_keys === default_keys && <AutomaticSummaryNote
        count={default_keys.length}
        has_reference={outputs_ref.length > 0}
      />}
      {!no_runs_state && selected_metrics.length > 0 && <SummaryOptions>
        {!!onAggregation && <AggregationSelect metrics={defined_metrics} value={forced_aggregation} onChange={onAggregation}/>}
        {!!onCountsAll && (not_matched.length > 0 || nb_new_alone > 0) && <CountedRuns
          not_matched={not_matched}
          nb_new_alone={selected_metrics.every(m => summary_aggregation(m) === 'sum') ? 0 : nb_new_alone}
          new_label={several?.[0].label ?? labels.new}
          reference_label={labels.reference}
          counts_all={counts_all}
          onChange={onCountsAll}
        />}
        {failed_runs}
      </SummaryOptions>}
      {!no_runs_state && selected_metrics.length > 0 && !!several && <SidesSummary sides={several} metrics={selected_metrics} counts_all={counts_all}/>}
      {!no_runs_state && selected_metrics.length > 0 && !several && <SummaryScroll><SummaryTable aria-label="Summary of the metrics">
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col" className="number" title={number_title(labels.new)}>
              <span aria-hidden style={swatch(labels.colors.new.css)}/>{labels.new}{aggregation && ` ${aggregation_name(aggregation)}`}
            </th>
            {columns.reference && <>
              <th scope="col">Change</th>
              <th scope="col" className="number" title={number_title(labels.reference)}>
                <span aria-hidden style={swatch(labels.colors.reference.css)}/>{labels.reference}{aggregation && ` ${aggregation_name(aggregation)}`}
              </th>
            </>}
            {columns.target && <th scope="col">Target</th>}
            <th scope="col">{breakdown_by_tag ? 'Runs by tag' : 'Runs'}</th>
          </tr>
        </thead>
        <tbody>
          {selected_metrics.map(m =>
            <MetricSummary
              key={m.key}
              metric={m}
              summary={summary}
              counted_ref={counted_ref}
              counts_all={counts_all}
              outputs_by_tag={breakdown_by_tag ? outputs_by_tag : undefined}
              columns={columns}
              sides={labels}
              is_new={!!metrics?.new_key_metrics?.includes(m.key)}
            />
          )}
        </tbody>
      </SummaryTable></SummaryScroll>}
      {!no_runs_state && <HiddenChanges changes={hidden_changes} onShow={keys => setSelectedKeys([...selected_keys, ...keys])}/>}
      {!no_runs_state && <UndeclaredMetricsNote metrics={selected_metrics}/>}
    </div>
  );
};

// Metrics not shown whose runs changed vs the baseline's: of the result where the most runs got worse
const hidden_changes_of = (sides, metrics) => {
  const base = sides.find(side => side.is_base);
  const by_metric = new Map();
  for (const side of sides) {
    if (side === base || side.nb_matched === 0) continue;
    // the runs both have
    const pairs = side.runs.map((run, i) => [run, base.runs[i]]).filter(([run, base_run]) => run && base_run);
    for (const change of unshown_changes(pairs.map(([run]) => run), pairs.map(([, base_run]) => base_run), metrics)) {
      const known = by_metric.get(change.metric.key);
      if (!known || (change.worse ?? 0) > (known.worse ?? 0)) by_metric.set(change.metric.key, { ...change, side: side.label });
    }
  }
  return [...by_metric.values()].sort((a, b) => (b.worse ?? 0) - (a.worse ?? 0));
};

// Whether the numbers count the runs that failed, with the metrics they sent before. Only when some did.
// failed: [{ label, count }], per result that has some
const FailedRuns = ({ failed, counts, onChange }) => {
  const which = `${failed.map(({ label, count }) => `${count} of ${label}`).join(', ')}`;
  const one = failed.length === 1 && failed[0].count === 1;
  return <span>
    {!!onChange && <Switch
      inline
      checked={counts}
      onChange={e => onChange(e.currentTarget.checked)}
      label="Count failed runs"
      style={{ margin: '0 10px 0 0' }}
    />}
    <span className={counts ? undefined : Classes.TEXT_MUTED}>{counts
      ? `Counts ${one ? 'a failed run' : 'failed runs'} (${which}), with what ${one ? 'it' : 'they'} sent before failing.`
      : `Leaves out ${one ? 'a failed run' : 'failed runs'} (${which}).`}</span>
  </span>;
};

const MixedParameters = ({ sides }) => {
  const mixed = sides.filter(side => mixed_parameters(side.counted).length > 0);
  return mixed.length > 0 && <Callout intent={Intent.WARNING}>
    {mixed.map(side => side.label).join(', ')}: the numbers below are over all the runs, possibly with tuning <strong>parameters mixed together.</strong>
  </Callout>;
};

// How to make one number of the runs': as each metric's definition says, or the same way for all. The page's link keeps it.
const AggregationSelect = ({ metrics, value, onChange }) => {
  const own = common_aggregation(metrics);
  const name = aggregation => capitalized(aggregation_name(aggregation));
  return <HTMLSelect
    minimal
    aria-label="How to combine the runs"
    title="How the runs' values make one number, for each metric. The geometric mean suits runs of very different sizes: 10% faster counts the same on a short and a long one."
    value={value ?? ''}
    onChange={e => onChange(e.target.value || undefined)}
    options={[
      { value: '', label: own ? name(own) : "As each metric says" },
      ...AGGREGATIONS.filter(aggregation => aggregation !== own).map(aggregation => ({ value: aggregation, label: name(aggregation) })),
      // a link can ask for the metrics' own
      ...(value && value === own ? [{ value, label: name(value) }] : []),
    ]}
  />;
};

// Which runs the numbers count: the new ones and the reference's matched with them, or all of them. Only when it matters:
// some have no match. It says which, whatever people pick.
// not_matched: [{ label, count }], per reference that has some. nb_new_alone: how many new runs aren't compared
const CountedRuns = ({ not_matched, nb_new_alone, new_label, reference_label, counts_all, onChange }) => {
  if (not_matched.length === 0 && nb_new_alone === 0) return null;
  const one = not_matched.length === 1 ? not_matched[0] : null;
  const total = not_matched.reduce((sum, { count }) => sum + count, 0);
  const which = not_matched.map(({ label, count }) => `${count} of ${label}`).join(', ');
  const runs = one ? `${one.count} run${one.count === 1 ? '' : 's'} of ${one.label}` : `runs (${which})`;
  const name = nb_new_alone > 0 ? "Runs to count" : one ? `Runs of ${one.label} to count` : "Runs of the references to count";
  const alone = [
    not_matched.length > 0 && `${runs} without a match in ${new_label}`,
    nb_new_alone > 0 && `${nb_new_alone} run${nb_new_alone === 1 ? '' : 's'} of ${new_label} without a match in ${reference_label}`,
  ].filter(Boolean).join(' and ');
  return <>
    <SegmentedControl
      size="small"
      aria-label={name}
      value={counts_all ? 'all' : 'matched'}
      onValueChange={value => onChange(value === 'all')}
      options={[{ value: 'matched', label: 'Matched runs' }, { value: 'all', label: 'All runs' }]}
    />
    <span className={Classes.TEXT_MUTED}>{counts_all
      ? `Includes ${alone}: part of the change can come from ${total + nb_new_alone === 1 ? 'it' : 'them'}.`
      : `Leaves out ${alone}.`}</span>
  </>;
};
const SummaryOptions = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  margin: 12px 0;
  &:empty { display: none; }
`;

const SidesTable = styled(SummaryTable)`
  width: auto;
  && th, && td { vertical-align: top; }
  && thead th { vertical-align: bottom; }
  && thead th.metric-name { max-width: 170px; }
  & thead small, & td small {
    display: block;
    font-size: 11px;
    font-weight: 400;
    line-height: 16px;
    color: var(--qa-text-muted);
  }
  /* the names stay in view when there are many metrics */
  & tr > :first-child {
    position: sticky;
    left: 0;
    z-index: 1;
    background: var(--qa-surface);
  }
  & tbody tr.is-base > * { background: color-mix(in srgb, var(--side-color) 9%, var(--qa-surface)); }
  & tbody tr.is-base > :first-child { box-shadow: inset 3px 0 0 var(--side-color); }
  & .value { color: var(--qa-text); }
  & .is-best .value { font-weight: 700; }
  & .delta { display: block; font-size: 12px; line-height: 16px; color: var(--qa-text-muted); }
  & .delta.better { color: var(--qa-text-success); }
  & .delta.worse, & td small.is-bad { color: var(--qa-text-danger); }
  & td small.is-partial { color: var(--qa-text-warning); }
`;

// Which of several results is the best? A row per result, a column per metric: the best in bold, the change vs the baseline
// under each number, and what the number hides (comparison/summary.js).
const SidesSummary = ({ sides, metrics, counts_all }) => {
  const baseline = sides.find(side => side.is_base);
  const cells = useMemo(() => metrics.map(m => summary_cells(sides, m)), [sides, metrics]);
  const aggregation = common_aggregation(metrics);
  const total = sides[0].runs.length;
  const runs = count => `${count} run${count === 1 ? '' : 's'}`;
  return <>
    <p className={Classes.TEXT_MUTED} style={note_style}>
      {aggregation ? `The ${aggregation_name(aggregation)} over each result's runs` : "Over each result's runs"}, the best in bold. Under it, the change vs <b>{baseline.label}</b>, the baseline.
    </p>
    <SummaryScroll><SidesTable aria-label="Summary of the metrics, for each result">
      <thead>
        <tr>
          <th scope="col">Result</th>
          <th scope="col" className="number" title={counts_all ? 'The finished runs of each result' : `The finished runs that match those of ${sides[0].label}`}>Runs</th>
          {metrics.map(m => <th scope="col" key={m.key} className="number metric-name">
            <SummaryMetricName metric={m}/>
            <small>{[
              !aggregation && aggregation_name(summary_aggregation(m)),
              has_target(m) ? `target ${m.smaller_is_better ? '≤' : '≥'} ${format_metric(m.target, m)}` : is_direction_unknown(m) ? null : `${m.smaller_is_better ? 'lower' : 'higher'} is better${m.direction_guessed ? ' (a guess)' : ''}`,
            ].filter(Boolean).join(', ')}</small>
          </th>)}
        </tr>
      </thead>
      <tbody>
        {sides.map((side, s) => <tr key={side.key} className={side.is_base ? 'is-base' : undefined} style={{ '--side-color': side.color.css }}>
          <th scope="row">
            <SideLabel color={side.color.css} label={side.label} editable={false}/>
            {side.is_base && <span role="img" aria-label="the baseline" title={`${side.label} is the baseline: the other results are compared to it`} style={{ marginLeft: 6, color: 'var(--side-color)' }}><Icon icon="alignment-bottom" size={11}/></span>}
          </th>
          {side.loading
            ? <td colSpan={metrics.length + 1}><span className={Classes.SKELETON}>Loading the runs of this result</span></td>
            : side.error
              ? <td colSpan={metrics.length + 1} className={Classes.TEXT_MUTED}>Could not load its runs</td>
            : side.counted.length === 0
              ? <td colSpan={metrics.length + 1} className={Classes.TEXT_MUTED}>No finished run matches those of {sides[0].label}</td>
              : <>
                <td className="number">
                  {side.nb_matched < total && !counts_all ? side.nb_matched : side.counted.length}
                  {side.nb_matched < total && <small className="is-partial">{counts_all ? `matches ${side.nb_matched} ` : ''}of {total}</small>}
                </td>
                {metrics.map((m, i) => <SummaryCell key={m.key} cell={cells[i][s]} metric={m} side={side} baseline={baseline} runs={runs} is_partial_side={side.nb_matched < total} counts_all={counts_all}/>)}
              </>}
        </tr>)}
      </tbody>
    </SidesTable></SummaryScroll>
  </>;
};

// (React warns of a `key` among spread props)
const SummaryMetricName = ({ metric: { key: _key, ...metric } }) => <MetricHeader condensed {...metric}/>;

const SummaryCell = ({ cell, metric: m, side, baseline, runs, is_partial_side, counts_all }) => {
  if (cell.count === 0) return <td className="number" aria-label="No value"><span className={Classes.TEXT_MUTED} aria-hidden>–</span></td>;
  return <td className={`number ${cell.is_best ? 'is-best' : ''}`}>
    <span className="value" title={`${m.label}, ${side.label}: ${aggregation_name(summary_aggregation(m))} of ${runs(cell.count)}${cell.is_best ? ', the best' : ''}`}>{is_number(cell.value) ? format_metric(cell.value, m) : <NoGeomean/>}</span>
    {cell.is_best && <span className="qa-sr-only"> (the best)</span>}
    <BaselineDelta cell={cell} metric={m} label={side.label} baseline_label={baseline.label}/>
    {/* the row says it already when its runs are missing for every metric */}
    {cell.is_partial && !is_partial_side && <small className="is-partial">{counts_all ? `matches ${cell.covered} of ${cell.most}` : `over ${runs(cell.count)} only`}</small>}
    {!!cell.worse && <small className="is-bad" title={`On ${runs(cell.worse)}, ${side.label} is worse than ${baseline.label}: the ${aggregation_name(summary_aggregation(m))} doesn't show it`}>{runs(cell.worse)} worse</small>}
    {cell.misses > 0 && <small className="is-bad">{cell.misses} of {cell.count} miss{cell.misses === 1 ? 'es' : ''} the target</small>}
  </td>;
};

const NoSummaryMetrics = () => {
  const { docs_root } = useSiteConfig();
  return <NonIdealState
    icon="th-list"
    title="No metrics to summarize"
    description={<p>
      The runs don't have metrics with numbers: return them from your <code>run()</code> function.{" "}
      <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/computing-quantitative-metrics`}>Learn more</a>
    </p>}
  />;
};

const note_style = { margin: '12px 0 0' };

// The project didn't choose which metrics to summarize
const AutomaticSummaryNote = ({ count, has_reference }) => {
  const { docs_root } = useSiteConfig();
  return <p className={Classes.TEXT_MUTED} style={note_style}>
    {has_reference
      ? `The ${count} metrics to look at first: those with targets, those that say which way is better, then those that changed the most.`
      : `The first ${count} metrics.`}{" "}
    Pick others above. To choose those shown by default, mark them with <code>key=True</code>, or star them in Admin → Quality.{" "}
    <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/computing-quantitative-metrics#choosing-the-metrics-shown-by-default`}>Learn more</a>
  </p>;
};

// e.g. "4 of 8 runs worse", in the Metrics Diff's words
const change_words = c => {
  const total = c.changed + c.unchanged;
  const runs = count => count < total ? `${count} of ${total} runs` : count === 1 ? 'the run' : `all ${count} runs`;
  if (c.worse > 0) return <span className="worse">{runs(c.worse)} worse</span>;
  if (c.better > 0) return <span className="better">{runs(c.better)} better</span>;
  return `${runs(c.changed)} changed`;
};
const max_hidden_named = 3;
const HiddenChangesNote = styled.p`
  margin: 12px 0 0;
  .name { color: var(--qa-text); }
  .worse { color: var(--qa-text-danger); }
  .better { color: var(--qa-text-success); }
  .bp6-button { vertical-align: baseline; }
`;

// Metrics the Summary doesn't show whose runs changed vs their reference run: worse, or more than 1% either way.
// e.g. "Not shown, but changed: Runtime, 4 runs worse. Show". Nothing when nothing hidden changed.
// changes: unshown_changes(), onShow(keys) adds them to the Summary
const HiddenChanges = ({ changes, onShow }) => {
  if (changes.length === 0) return null;
  const named = changes.slice(0, max_hidden_named);
  const more = changes.length - named.length;
  return <HiddenChangesNote className={Classes.TEXT_MUTED} title="Counted like the Diff's columns: the runs whose value changed vs their reference run's">
    Not shown, but changed:{' '}
    {named.map((c, i) => <Fragment key={c.metric.key}>
      {i > 0 && ' · '}
      <span className="name">{c.metric.label}</span>, {change_words(c)}{!!c.side && ` in ${c.side}`}
    </Fragment>)}
    {more > 0 && ` · and ${more} more`}{' '}
    <Button
      size="small"
      variant="minimal"
      intent={Intent.PRIMARY}
      text={changes.length === 1 ? "Show it" : "Show them"}
      onClick={() => onShow(changes.map(c => c.metric.key))}
    />
  </HiddenChangesNote>;
};

// Helps declare metrics: the web app can't tell good from bad without knowing which way is better
const UndeclaredMetricsNote = ({ metrics }) => {
  const { docs_root } = useSiteConfig();
  const unknown = metrics.filter(is_direction_unknown), guessed = metrics.filter(m => m.direction_guessed);
  if (unknown.length === 0 && guessed.length === 0) return null;
  const names = list => list.slice(0, 3).map(m => m.label).join(', ') + (list.length > 3 ? ` and ${list.length - 3} more` : '');
  return <p className={Classes.TEXT_MUTED} style={note_style}>
    Higher or lower is better?{" "}
    {guessed.length > 0 && <>For {names(guessed)}, QA-Board guesses it from the name. </>}
    {unknown.length > 0 && <>{guessed.length > 0 ? 'It' : 'QA-Board'} doesn't know for {names(unknown)}: it shows their changes in neutral colors. </>}
    <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/computing-quantitative-metrics#declaring-metrics`}>Declare them</a> where your code computes them.
  </p>;
};

const filterMetric = (query, metric) => match_query(query)(`${metric.key} ${metric.label} ${metric.short_label}`);
const noMetrics = <MenuItem disabled={true} text="No matching metrics." />;

// Picks metrics among those the batch has.
// selected: keys of metrics, onChange(keys). Selected metrics the batch doesn't have stay selected.
const MetricSelect = ({ available_metrics = {}, used_metrics, selected, onChange }) => {
  const items = Object.values(available_metrics).filter(m => used_metrics.has(m.key));
  const shown = selected.map(k => available_metrics[k]).filter(m => m && used_metrics.has(m.key));
  const is_selected = metric => selected.includes(metric.key);
  const toggle = metric => onChange(is_selected(metric) ? selected.filter(k => k !== metric.key) : [...selected, metric.key]);
  const renderMetric = (metric, { handleClick, modifiers }) => {
    if (!modifiers.matchesPredicate)
      return null;
    const { key, ...rest } = metric;
    return <MenuItem
      active={modifiers.active}
      icon={is_selected(metric) ? "tick" : "blank"}
      key={key}
      label={key}
      text={<MetricHeader {...rest} show_suffix/>}
      onClick={handleClick}
      shouldDismissPopover={false}
    />;
  };
  return <MultiSelect
    items={items}
    itemPredicate={filterMetric}
    itemRenderer={renderMetric}
    onItemSelect={toggle}
    tagRenderer={({ key: _key, ...m }) => <MetricHeader condensed {...m}/>}
    tagInputProps={{
      inputProps: { 'aria-label': 'Add a metric' },
      onRemove: (_tag, index) => onChange(selected.filter(k => k !== shown[index]?.key)),
      rightElement: selected.length > 0 ? <Button icon="cross" aria-label="Clear" minimal onClick={() => onChange([])}/> : null,
    }}
    noResults={noMetrics}
    selectedItems={shown}
    placeholder="Choose metrics…"
    popoverProps={{ minimal: true }}
  />;
};

// e.g. "+3%", and "0%" for tiny changes, not "-0%"
const format_delta = delta_relative => {
  const percent = 100 * delta_relative;
  if (Math.abs(percent) < 0.5) return "0%";
  return `${percent > 0 ? "+" : ""}${percent_formatter.format(percent)}%`;
};

// How a value changed vs the baseline's, where several results are compared (metric_cells in src/comparison/sides.js):
// "+4%", colored when better or worse, and in words on hover: which way deltas read depends on the baseline.
// From a baseline's 0, or close to it, the change itself: "+2"
const BaselineDelta = ({ cell, metric, label, baseline_label, className = 'delta' }) => {
  if (cell.delta_relative === undefined) return null;
  if (!reads_as_percent(cell.delta_relative, metric)) {
    const words = `${label} is ${format_metric(Math.abs(cell.delta), metric)} ${cell.delta > 0 ? 'higher' : 'lower'} than ${baseline_label}, the baseline, which is ${format_metric(cell.value - cell.delta, metric)}`;
    return <span className={`${className} ${cell.change}`} title={words}>
      {cell.delta > 0 ? '+' : ''}{format_metric(cell.delta, metric, { unit: false })}
    </span>;
  }
  const tolerated = cell.tolerated && cell.delta !== 0 ? `, within the tolerance of ${tolerance_text(metric)}` : '';
  return <span className={`${className} ${cell.change}`} title={`${delta_words(label, cell.delta_relative, baseline_label)}${tolerated}`}>
    {cell.delta_relative === 0 ? '=' : format_delta(cell.delta_relative)}
  </span>;
};

// Values that aren't all above 0 have no geometric mean
const NoGeomean = () => <span title="No geometric mean: some values aren't above 0">–</span>;

const change_intent = (change, metric) => ({ better: Intent.SUCCESS, worse: Intent.DANGER })[change_direction(change, metric)] ?? Intent.DEFAULT;

// A side's color in the plots, next to its numbers
const swatch = color => ({ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: color, marginRight: 8, verticalAlign: 'middle' });

// sides: the names and colors of what we compare (useComparison().labels). columns: those of the table, the same on
// every row
// summary: summary_outputs(), counted_ref: the reference's runs to count, each once
const MetricSummary = ({ metric: m, summary, counted_ref, counts_all, outputs_by_tag, columns, sides, is_new }) => {
  const breakdown_by_tag = outputs_by_tag !== undefined;
  // The runs in the plots and the targets' counts
  const new_values = metric_values(summary.outputs_new, m.key);
  if (new_values.length === 0) return null;
  const ref_values = breakdown_by_tag ? [] : metric_values(counted_ref, m.key);
  // The numbers are over those compared, input by input: the same as GET /api/v1/commit/<sha>/compare, see utils/compare.js
  const compared = breakdown_by_tag || counts_all ? { new_values, ref_values } : compared_values(summary, m);
  const { aggregation: aggregation_, new_value, ref_value, delta, delta_relative, tolerated } = summary_stats(compared.new_values, compared.ref_values, m);
  const aggregation = aggregation_name(aggregation_);
  const new_pc_good = pass_rate(new_values, m), ref_pc_good = pass_rate(ref_values, m);
  const over = count => count < new_values.length ? `${count} of ${runs(new_values.length)}, those with a value in ${sides.reference} too` : runs(count);
  // e.g. 100 tests in 10 runs against 80 in 8: more, neither better nor worse
  const other_runs = aggregation_ === 'sum' && new_values.length !== ref_values.length;
  const runs = count => `${count} run${count === 1 ? '' : 's'}`;
  const { key: _key, ...header } = m;
  const direction = is_direction_unknown(m) ? undefined : better_when(m);

  return (
    <tr>
      <th scope="row" className="metric-name">
        <MetricHeader condensed {...header} hint={direction}/>
        {is_new && <Tooltip content="This commit's code marks it as a key metric. The project's owners haven't chosen it.">
          <Tag minimal round intent={Intent.PRIMARY} style={{ marginLeft: 6 }}>new</Tag>
        </Tooltip>}
      </th>
      {/* oxlint-disable-next-line jsx-a11y/control-has-associated-label -- the value is in the tooltip's target */}
      <td className="new number">
        <Tooltip content={`${m.label}: ${aggregation} ${new_value === null ? `needs values above 0` : `${m.scale * new_value}${m.suffix ?? ''}`} over ${over(compared.new_values.length)}`}>
          <span className="value">{new_value === null ? <NoGeomean/> : format_metric(new_value, m)}</span>
        </Tooltip>
        {columns.aggregation && <span className="aggregation">{aggregation}</span>}
      </td>
      {columns.reference && <>
        <td className="change">
          {/* near 0 a relative change means nothing (0.5 failed tests vs 0): the difference then */}
          {delta !== null && <Tooltip content={[
            `Change of the ${aggregation} vs ${sides.reference}: ${delta === 0 ? 'none' : delta_text(delta, m)}${delta !== 0 && reads_as_percent(delta_relative, m) ? ` (${signed(metric_formatter(100 * delta_relative))}%)` : ''}.`,
            tolerated !== undefined && delta !== 0 && `${tolerated ? 'Within' : 'Over'} the tolerance of ${tolerance_text(m)}.`,
            direction ?? direction_unknown,
            other_runs && `They don't have the same number of runs: ${new_values.length} and ${ref_values.length}.`,
          ].filter(Boolean).join(' ')}>
            <Tag intent={other_runs ? Intent.DEFAULT : change_intent({ delta, delta_relative, tolerated }, m)} minimal round>
              {reads_as_percent(delta_relative, m) ? format_delta(delta_relative) : delta_text(delta, m)}
            </Tag>
          </Tooltip>}
        </td>
        <td className="reference number">
          {ref_values.length > 0 && <Tooltip content={`${sides.reference}'s ${aggregation}: ${ref_value === null ? `needs values above 0` : `${m.scale * ref_value}${m.suffix ?? ''}`} over ${runs(ref_values.length)}`}>
            <span className="value">{ref_value === null ? <NoGeomean/> : format_metric(ref_value, m)}</span>
          </Tooltip>}
          {ref_values.length > 0 && columns.aggregation && <span className="aggregation">{aggregation}</span>}
        </td>
      </>}
      {columns.target && <td className="target">
        {new_pc_good !== null && <TargetStatus
          metric={m}
          new_pc_good={new_pc_good}
          new_count={new_values.length}
          ref_pc_good={ref_pc_good}
          ref_count={ref_values.length}
          sides={sides}
        />}
      </td>}
      <td className="plots">
        {breakdown_by_tag
          // in the colors of the tags' counts
          ? <BoxPlots
            series={Object.values(outputs_by_tag).map(outputs => metric_values(outputs, m.key))}
            metric={m}
            labels={Object.keys(outputs_by_tag).map(tag => `@${tag}`)}
            colors={Object.keys(outputs_by_tag).map((_, i) => plotly_palette(i))}
            show_labels
          />
          : <BoxPlots
            series={ref_values.length > 0 ? [new_values, ref_values] : [new_values]}
            metric={m}
            labels={[sides.new, sides.reference]}
            colors={[sides.colors.new.css, sides.colors.reference.css]}
            show_labels
          />}
      </td>
    </tr>
  );
};

export {
  MetricSelect,
  MetricsSummary,
  MetricTag,
  MetricsTags,
  card_metric_keys,
  BaselineDelta,
  MetricHeader,
  metric_formatter,
  format_metric,
  tolerance_text,
  from_text,
  percent_formatter,
};
