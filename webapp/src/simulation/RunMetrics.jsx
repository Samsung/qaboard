// The metrics of the run shown, under the panels: a field each, like the parameters, and how it changed from the original.
import { delta_intent, format_delta, format_metric } from "../components/metrics";
import { metric_info } from "../utils";

const is_number = value => typeof value === 'number' && !Number.isNaN(value);

/** [{key, label, title, value, delta, intent}], the metrics the run has. `original`: {} for the original run itself */
export const metric_fields = (keys, available_metrics, metrics, original) => keys
  .filter(key => key !== 'is_failed' && metrics[key] !== undefined && metrics[key] !== null)
  .map(key => {
    const info = metric_info(available_metrics, key);
    const [value, before] = [metrics[key], original[key]];
    // (from 0, a relative change means nothing)
    const change = is_number(value) && is_number(before) && before !== 0 ? (value - before) / Math.abs(before) : null;
    return {
      key,
      label: info.short_label ?? info.label ?? key,
      title: [info.label ?? key, info.description, before !== undefined && `Original: ${is_number(before) ? format_metric(before, info) : before}`].filter(Boolean).join('\n'),
      value: is_number(value) ? format_metric(value, info) : String(value),
      delta: change === null ? null : format_delta(change),
      intent: change === null ? 'none' : delta_intent(change, info.smaller_is_better),
    };
  });

export const RunMetrics = ({ keys, available_metrics, metrics, original }) => <dl className="qa-sim-metrics" aria-label="The run's metrics">
  {metric_fields(keys, available_metrics, metrics, original).map(({ key, label, title, value, delta, intent }) => <div key={key} title={title}>
    <dt>{label}</dt>
    <dd>{value}</dd>
    {delta !== null && <dd className="qa-sim-delta" data-intent={intent}>{delta}</dd>}
  </div>)}
</dl>;
