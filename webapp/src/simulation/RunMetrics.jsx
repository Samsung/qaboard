// The metrics of the run shown, under the panels: a field each, like the parameters, the original's value and
// how it changed.
import { change_intent, delta_text, format_delta, format_metric } from "../metrics/metricFormat";
import { metric_info } from "../metrics/metricDefinitions";
import { diff_cell, reads_as_percent } from "../utils/compare";
import { is_number } from "../utils/types";

/** [{key, label, title, value, before, delta, intent}], the metrics the run has. `original`: {} for the original run itself */
export const metric_fields = (keys, available_metrics, metrics, original) => keys
  .filter(key => key !== 'is_failed' && metrics[key] !== undefined && metrics[key] !== null)
  .map(key => {
    const info = metric_info(available_metrics, key);
    const [value, before] = [metrics[key], original[key]];
    const before_text = is_number(before) ? format_metric(before, info) : before === undefined || before === null ? null : String(before);
    const change = is_number(value) && is_number(before) ? diff_cell(value, before, info) : null;
    return {
      key,
      label: info.short_label ?? info.label ?? key,
      title: [info.label ?? key, info.description, before_text !== null && `Original run: ${before_text}`].filter(Boolean).join('\n'),
      value: is_number(value) ? format_metric(value, info) : String(value),
      before: before_text,
      delta: change === null ? null : reads_as_percent(change.delta_relative, info) ? format_delta(change.delta_relative) : delta_text(change.delta, info),
      intent: change === null ? 'none' : change_intent(change, info) ?? 'none',
    };
  });

export const RunMetrics = ({ keys, available_metrics, metrics, original }) => <dl className="qa-sim-metrics" aria-label="The run's metrics">
  {metric_fields(keys, available_metrics, metrics, original).map(({ key, label, title, value, before, delta, intent }) => <div key={key} title={title}>
    <dt>{label}</dt>
    <dd>{value}</dd>
    {before !== null && <dd className="qa-sim-before">was {before}</dd>}
    {delta !== null && <dd className="qa-sim-delta" data-intent={intent}>{delta}</dd>}
  </div>)}
</dl>;
