// The metrics of the run shown, under the panels: a field each, like the parameters, the original's value and
// how it changed. The project says which ones (its key metrics, or its metrics file), and people can choose others for
// themselves with the settings button.
import { useState } from "react";
import { Button, PopoverNext } from "@blueprintjs/core";

import { usePrefsStore } from "../stores/prefs";
import { card_metric_keys, has_value } from "../metrics/metricFormat";
import { PixelSign } from "./PixelIcons";
import { Search, matches, search_from } from "./RunPickers";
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

// more than people read: they search
const choices_limit = 200;

/**
 * What the run can show: {keys: those shown, choices: all it has, the project's first, own: whether people chose}
 * The project's are those of the runs' cards, then how long the run took.
 */
export const useMetricKeys = (project, metrics, values) => {
  const chosen = usePrefsStore(state => state.simulationMetrics[project]);
  const defaults = [...new Set([...card_metric_keys(metrics, values), 'compute_time'])].filter(key => has_value(values, key));
  const others = Object.keys(values).filter(key => key !== 'is_failed' && !defaults.includes(key) && has_value(values, key)).sort();
  const choices = [...defaults, ...others];
  return { keys: chosen ? choices.filter(key => chosen.includes(key)) : defaults, choices, chosen: chosen ?? defaults, own: !!chosen };
};

const Choices = ({ project, available_metrics, choices, chosen, own }) => {
  const [search, setSearch] = useState('');
  const setMetrics = usePrefsStore(state => state.setSimulationMetrics);
  const label = key => metric_info(available_metrics, key).label ?? key;
  const found = choices.filter(key => matches(search, key, label(key)));
  return <div className="qa-sim-picker qa-sim-choices">
    <b>Metrics to show</b>
    {choices.length > search_from && <Search value={search} onChange={setSearch} placeholder="Find a metric"/>}
    <div role="group" aria-label="Metrics to show">
      {found.slice(0, choices_limit).map(key => <label key={key}>
        <input type="checkbox" checked={chosen.includes(key)} onChange={event => setMetrics(project, event.target.checked ? [...chosen, key] : chosen.filter(other => other !== key))}/>
        {label(key)}
      </label>)}
      {found.length === 0 && <span>No metric matches</span>}
      {found.length > choices_limit && <span>The first {choices_limit} metrics: type to find others</span>}
    </div>
    <Button size="small" text="Back to the project's metrics" disabled={!own} onClick={() => setMetrics(project, null)}/>
  </div>;
};

export const MetricsSettings = props => <span className="qa-sim-gear"><PopoverNext placement="top-end" minimal popoverClassName="qa-sim-menu qa-sim-metrics-menu" content={<Choices {...props}/>}>
  <Button size="small" variant="minimal" icon={<PixelSign name="gear"/>} aria-label="Choose the metrics" title="Choose the metrics you see here. Others keep theirs"/>
</PopoverNext></span>;
