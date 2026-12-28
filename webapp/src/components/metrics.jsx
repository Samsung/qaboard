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
} from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { logTickValues } from "./logTicks";
import { box_stats, linear_ticks, jittered_points, spaced_ticks } from "./boxPlots";
import { RunBadge } from "./tags";
import { AddedMetricMark } from "./AddedMetricMark";
import { format, plotly_palette, match_query, metric_info, with_undeclared_metrics } from "../utils";
import { summary_outputs, metric_values, summary_stats, mixed_parameters, changed_metrics, is_number } from "../utils/compare";
import { useLabels, useSiteConfig } from "../hooks";
import { format_fixed, unshown_changes } from "./metricsTable/stats";
import { delta_words } from "../comparison/sides";
import { NonIdealState } from "./states";
import { Callout } from "./headings";



const metric_formatter = (value, metric) => {
  if (isNaN(value)) {
    return value
  }
  // 3 significant digits by default
  return format(value, {precision: metric?.precision ?? 3})
  // This doesn't support scientific notation.. but above there
  // are not thousant separators... ^^
  // return value.toLocaleString({
  //   minimumSignificantDigits: metric?.precision ?? 3,
  //   maximumSignificantDigits: metric?.precision ?? 3,
  // })
}
// A metric's value as cards and tables show it: scaled, with the metric's precision, or the `decimals` of its column
// so that numbers line up, and its unit unless `unit` is false
const format_metric = (value, metric, { decimals, unit = true } = {}) => {
  const scaled = value * (metric.scale ?? 1);
  const text = decimals === undefined ? metric_formatter(scaled, metric) : format_fixed(scaled, decimals, v => metric_formatter(v, metric));
  return unit ? `${text}${metric.suffix ?? ''}` : text;
};
const percent_formatter = new Intl.NumberFormat("en-US", {
  style: "decimal",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0
});

// For metrics that don't say which way is better, e.g. those that were not declared
const direction_unknown = "QA-Board doesn't know if higher or lower values are better: it shows changes in neutral colors.";
const is_direction_unknown = metric => metric.smaller_is_better === null;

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
  if (value_ref && value_ref !== value) {
    const delta_relative = (value - value_ref) / value_ref;
    const neutral_threshold = metric_info.target_passfail ? 0 : 0.01
    let intent_compare;
    if (is_direction_unknown(metric_info))
      intent_compare = Intent.DEFAULT;
    else if (delta_relative > neutral_threshold)
      intent_compare = metric_info.smaller_is_better ? Intent.DANGER : Intent.SUCCESS;
    else if (delta_relative < -neutral_threshold)
      intent_compare = metric_info.smaller_is_better ? Intent.SUCCESS : Intent.DANGER;
    else intent_compare = Intent.DEFAULT;
    compare_tag = <Tag round minimal intent={intent_compare} htmlTitle="vs the reference run">{format_delta(delta_relative)}</Tag>;
  }

  // Colors are for what needs a look: a metric that misses its target is red, one that meets it stays neutral (it's
  // the expected case, and most metrics are in it). How it changed vs the reference has its own colors, in compare_tag.
  const misses_target =
    (value > metric_info.target && metric_info.smaller_is_better) ||
    (value < metric_info.target && !metric_info.smaller_is_better);
  const has_target = !!metric_info.target && !is_direction_unknown(metric_info);
  const { key: _key, ...metric_info_rest } = metric_info;
  return <CompoundTag
    style={{margin: '3px', paddingTop: "0px", paddingBottom: "0px"}}
    minimal
    intent={has_target && misses_target ? Intent.DANGER : null}
    leftContent={<MetricHeader condensed {...metric_info_rest}/>}
  >
    {value_component}
    <AddedMetricMark added={added_metrics?.[metric_info.key]} metric={metric_info}/>
    {compare_tag}
  </CompoundTag>;
};


// The metrics run cards show: those picked, else the run's first few, declared or not
const card_metric_keys = (selected_metrics, available_metrics, metrics_new) => selected_metrics?.length > 0
  ? selected_metrics
  : Object.keys(with_undeclared_metrics(available_metrics, Object.keys(metrics_new))).filter(key => metrics_new[key] !== undefined).slice(0, 6);

// The run's metrics, with how they changed vs the reference run's
const MetricsTags = memo(({ metrics_new, metrics_ref, available_metrics = {}, selected_metrics, added_metrics }) => {
  const keys = card_metric_keys(selected_metrics, available_metrics, metrics_new);
  return keys
    .filter(key => metrics_new[key] !== undefined)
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
// (new's median) and its change, then the reference's, the target, and the runs' distribution, each in its column.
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
  if (metric.target && !is_direction_unknown(metric)) {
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

// labels: what the commit page calls the new and reference results, and their colors (useComparison().labels)
const MetricsSummary = ({ new_batch, ref_batch, breakdown_by_tag, metrics, selected_metrics: selected_metrics_, labels: labels_ }) => {
  const labels = useLabels(labels_);
  const { available_metrics = {}, summary_metrics = [] } = metrics ?? {};
  const used_metrics = new_batch?.used_metrics;

  // The same runs as GET /api/v1/commit/<sha>/compare, see utils/compare.js
  const { outputs_new, outputs_ref } = useMemo(
    () => new_batch?.filtered ? summary_outputs(new_batch, ref_batch?.filtered ? ref_batch : no_runs) : { outputs_new: [], outputs_ref: [] },
    [new_batch, ref_batch],
  );
  // By default we show the metrics we were given, or the project's summary metrics,
  // else those that changed the most vs the reference.
  const configured_keys = selected_metrics_?.map(m => m.key) ?? (Array.isArray(summary_metrics) && summary_metrics.length > 0 ? summary_metrics : null);
  const is_automatic = configured_keys === null;
  const changed_keys = useMemo(
    () => is_automatic ? changed_metrics(outputs_new, outputs_ref, Object.keys(available_metrics).filter(k => used_metrics?.has(k))) : [],
    [is_automatic, outputs_new, outputs_ref, available_metrics, used_metrics],
  );
  const default_keys = is_automatic ? changed_keys : configured_keys;
  // Users can change the selection, until the configuration changes: not when runs finish or are filtered.
  const default_signature = is_automatic ? '(automatic)' : configured_keys.join('\n');
  const [user_selection, setUserSelection] = useState(null);
  const selected_keys = user_selection?.default_signature === default_signature ? user_selection.keys : default_keys;
  const selected_metrics = selected_keys.map(k => metric_info(available_metrics, k));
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
    return unshown_changes(outputs_new, outputs_new.map(o => ref_batch.outputs[o.reference_id]), hidden);
  }, [breakdown_by_tag, ref_batch, shown_signature, available_metrics, used_metrics, new_batch, outputs_new]);
  const { tags, outputs_by_tag } = useMemo(
    () => breakdown_by_tag ? tags_breakdown(outputs_new) : { tags: {}, outputs_by_tag: {} },
    [breakdown_by_tag, outputs_new],
  );

  if (new_batch === null) return <span />;

  const batch_data = new_batch.data || {};
  const has_runs = new_batch.filtered?.outputs?.length > 0;
  const is_filtered = Object.keys(new_batch.outputs ?? {}).length > (new_batch.filtered?.outputs?.length ?? 0);
  const no_runs_state = outputs_new.length === 0 && <NonIdealState
    icon={is_filtered && !has_runs ? "filter" : "inbox"}
    title={is_filtered && !has_runs ? "No finished run matches the filter" : "No finished run to summarize yet"}
    description={has_runs ? "The summary appears once runs finish." : undefined}
  />;
  // the same columns on every row. Broken down by tag, the reference isn't shown
  const columns = {
    reference: !breakdown_by_tag && outputs_ref.length > 0,
    target: selected_metrics.some(has_target),
  };
  return (
    <div>
      {/* only the runs we aggregate: e.g. not after filtering on one configuration */}
      {(!batch_data.optimization && mixed_parameters(outputs_new).length > 0) && (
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
      {!no_runs_state && selected_metrics.length > 0 && <SummaryScroll><SummaryTable aria-label="Summary of the metrics">
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col" className="number" title={`The median of ${labels.new}'s runs`}>
              <span aria-hidden style={swatch(labels.colors.new.css)}/>{labels.new} median
            </th>
            {columns.reference && <>
              <th scope="col">Change</th>
              <th scope="col" className="number" title={`The median of ${labels.reference}'s runs`}>
                <span aria-hidden style={swatch(labels.colors.reference.css)}/>{labels.reference} median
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
              outputs_new={outputs_new}
              outputs_ref={outputs_ref}
              outputs_by_tag={breakdown_by_tag ? outputs_by_tag : undefined}
              columns={columns}
              sides={labels}
            />
          )}
        </tbody>
      </SummaryTable></SummaryScroll>}
      {!no_runs_state && <HiddenChanges changes={hidden_changes} onShow={keys => setSelectedKeys([...selected_keys, ...keys])}/>}
      {!no_runs_state && <UndeclaredMetricsNote metrics={selected_metrics}/>}
    </div>
  );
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
      ? `The ${count} metrics that changed the most vs the reference.`
      : `The first ${count} metrics.`}{" "}
    Pick others above, or choose those shown by default with <code>summary_metrics</code> in your metrics file.{" "}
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
      <span className="name">{c.metric.label}</span>, {change_words(c)}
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
  const unknown = metrics.filter(is_direction_unknown);
  if (unknown.length === 0) return null;
  const names = unknown.slice(0, 3).map(m => m.label).join(', ') + (unknown.length > 3 ? ` and ${unknown.length - 3} more` : '');
  return <p className={Classes.TEXT_MUTED} style={note_style}>
    Higher or lower is better? QA-Board doesn't know for {names}: it shows their changes in neutral colors.{" "}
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

// How a value changed vs the anchor's, where several results are compared (metric_cells in src/comparison/sides.js):
// "+4%", colored when better or worse, and in words on hover: which way deltas read depends on the anchor.
// From an anchor's 0, the change itself: "+2"
const AnchorDelta = ({ cell, metric, label, anchor_label, className = 'delta' }) => {
  if (cell.delta_relative === undefined) return null;
  if (cell.delta_relative === null) {
    const words = `${label} is ${format_metric(Math.abs(cell.delta), metric)} ${cell.delta > 0 ? 'higher' : 'lower'} than ${anchor_label}, the anchor, which is 0`;
    return <span className={`${className} ${cell.change}`} title={words}>
      {cell.delta > 0 ? '+' : ''}{format_metric(cell.delta, metric, { unit: false })}
    </span>;
  }
  return <span className={`${className} ${cell.change}`} title={delta_words(label, cell.delta_relative, anchor_label)}>
    {cell.delta_relative === 0 ? '=' : format_delta(cell.delta_relative)}
  </span>;
};

const delta_intent = (delta_relative, smaller_is_better) => {
  if (smaller_is_better === null) return Intent.DEFAULT;
  if (delta_relative > 0.01) return smaller_is_better ? Intent.DANGER : Intent.SUCCESS;
  if (delta_relative < -0.01) return smaller_is_better ? Intent.SUCCESS : Intent.DANGER;
  return Intent.DEFAULT;
};

// A side's color in the plots, next to its numbers
const swatch = color => ({ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: color, marginRight: 8, verticalAlign: 'middle' });

// sides: the names and colors of what we compare (useComparison().labels). columns: those of the table, the same on
// every row
const MetricSummary = ({ metric: m, outputs_new, outputs_ref, outputs_by_tag, columns, sides }) => {
  const breakdown_by_tag = outputs_by_tag !== undefined;
  // The same numbers as GET /api/v1/commit/<sha>/compare, see utils/compare.js
  const new_values = metric_values(outputs_new, m.key);
  if (new_values.length === 0) return null;
  const ref_values = breakdown_by_tag ? [] : metric_values(outputs_ref, m.key);
  const { new_med, ref_med, delta_relative, new_pc_good, ref_pc_good } = summary_stats(new_values, ref_values, m);
  const delta_absolute = ref_values.length > 0 ? new_med - ref_med : NaN;
  const runs = count => `${count} run${count === 1 ? '' : 's'}`;
  const { key: _key, ...header } = m;
  const direction = is_direction_unknown(m) ? undefined : `${m.smaller_is_better ? 'Lower' : 'Higher'} is better.`;

  return (
    <tr>
      <th scope="row" className="metric-name">
        <MetricHeader condensed {...header} hint={direction}/>
      </th>
      {/* oxlint-disable-next-line jsx-a11y/control-has-associated-label -- the value is in the tooltip's target */}
      <td className="new number">
        <Tooltip content={`${m.label}: median ${m.scale * new_med}${m.suffix ?? ''} over ${runs(new_values.length)}`}>
          <span className="value">{format_metric(new_med, m)}</span>
        </Tooltip>
      </td>
      {columns.reference && <>
        <td className="change">
          {Number.isFinite(delta_relative) && <Tooltip content={`Change of the median vs ${sides.reference}: ${delta_relative > 0 ? '+' : ''}${metric_formatter(100 * delta_relative)}%. ${direction ?? direction_unknown}`}>
            <Tag intent={delta_intent(delta_relative, m.smaller_is_better)} minimal round>{format_delta(delta_relative)}</Tag>
          </Tooltip>}
          {/* from 0 a relative change means nothing (0.5 failed tests vs 0): the difference then */}
          {!Number.isFinite(delta_relative) && Number.isFinite(delta_absolute) && <Tooltip content={`Change of the median vs ${sides.reference}, from 0: ${delta_absolute > 0 ? '+' : ''}${format_metric(delta_absolute, m)}. ${direction ?? direction_unknown}`}>
            <Tag intent={delta_intent(Math.sign(delta_absolute), m.smaller_is_better)} minimal round>{delta_absolute === 0 ? '=' : `${delta_absolute > 0 ? '+' : ''}${format_metric(delta_absolute, m)}`}</Tag>
          </Tooltip>}
        </td>
        <td className="reference number">
          {ref_values.length > 0 && <Tooltip content={`${sides.reference}'s median: ${m.scale * ref_med}${m.suffix ?? ''} over ${runs(ref_values.length)}`}>
            <span className="value">{format_metric(ref_med, m)}</span>
          </Tooltip>}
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
  AnchorDelta,
  delta_intent,
  format_delta,
  MetricHeader,
  metric_formatter,
  format_metric,
  percent_formatter,
};
