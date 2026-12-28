// A run's metrics, as tags
import { memo } from "react";
import { Tag, Intent, CompoundTag, Tooltip } from "@blueprintjs/core";

import { RunBadge, badge_text } from "../components/tags";
import { AddedMetricMark } from "./AddedMetricMark";
import { metric_info } from "./metricDefinitions";
import { is_same_value, diff_cell, reads_as_percent, is_absolute, misses_target } from "../utils/compare";
import { is_number } from "../utils/types";
import { direction_unknown, metric_formatter, delta_text, format_delta, from_text, format_metric, tolerance_text, change_intent, has_value, card_metric_keys } from "./metricFormat";

// `hint`: how the view shows the metric
export const MetricHeader = ({short_label, label, description, condensed=false, suffix, show_suffix=false, smaller_is_better, hint}) => {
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
export const MetricTag = ({ metrics_new, metrics_ref, metric_info, added_metrics }) => {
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
      const title = `${delta_text(change.delta, metric_info)} vs the reference run's ${format_metric(value_ref, metric_info)}${change.tolerated ? `, within the tolerance of ${tolerance_text(metric_info)}` : ''}`;
      compare_tag = <Tag round minimal intent={change_intent(change, metric_info)} htmlTitle={title}>{text}</Tag>;
    }
  } else if (value_ref && has_value(metrics_ref, metric_info.key) && !is_same_value(value, value_ref)) {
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

// The run's metrics, with how they changed vs the reference run's
export const MetricsTags = memo(({ metrics_new, metrics_ref, available_metrics = {}, selected_metrics, added_metrics }) => {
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
