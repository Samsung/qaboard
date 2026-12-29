// The order and the groups of the runs, next to the title of the views that list them. In the URL: every view shows the
// runs in the same order, and links keep it.
import { useEffect } from "react";
import { Button, HTMLSelect, Intent, Tooltip } from "@blueprintjs/core";

import { change_key, changed_metric, default_sort_order, order_labels, run_sort_keys } from "../selectors/sorting";
import { group_options, no_group } from "../selectors/groups";
import { updateSelected } from "../routing/selection";
import { useComparison } from "../comparison/useComparison";
import { metric_info } from "../metrics/metricDefinitions";
import { sorts_by_spread } from "../comparison/sides";
import "./attention.css";

const no_outputs = {};

const SortControl = ({ sorting, new_batch, available_metrics, sides }) => {
  const outputs = Object.values(new_batch.outputs ?? no_outputs);
  const { by, order, default_by } = sorting;
  // batches and databases when they differ, or when sorted by them
  const values = { 'data.batch': o => o.data?.batch, test_input_database: o => o.test_input_database };
  const run_keys = Object.keys(run_sort_keys)
    .filter(key => !values[key] || key === by || new Set(outputs.map(values[key]).filter(Boolean)).size > 1);
  const tuned_params = (new_batch.sorted_extra_parameters ?? []).filter(param => new_batch.extra_parameters[param].size > 1);
  const metrics = keys => [...(keys ?? [])].map(key => available_metrics[key]).filter(Boolean);
  // not on what's selected: the control shows only its name
  const mark = key => key === default_by && key !== by ? ' (default)' : '';
  const [ascending, descending] = order_labels(by, available_metrics);
  return <>
    <span className="qa-runs-toolbar-item">
      Sort
      <HTMLSelect
        minimal
        aria-label="Sort runs by"
        value={by}
        // another key starts in its own default order, e.g. names A to Z but metrics worst first
        onChange={e => updateSelected({ sort_by: e.target.value === default_by ? undefined : e.target.value, sort_order: undefined }, { replace: true })}
      >
        <optgroup label="Runs">
          {run_keys.map(key => <option key={key} value={key}>{run_sort_keys[key].label}{mark(key)}</option>)}
        </optgroup>
        {tuned_params.length > 0 && <optgroup label="Tuning parameters">
          {tuned_params.map(param => <option key={param} value={param}>{param} ({new_batch.extra_parameters[param].size} values)</option>)}
        </optgroup>}
        <optgroup label="Metrics">
          {metrics(new_batch.used_metrics).map(m => <option key={m.key} value={m.key}>{m.label}{mark(m.key)}</option>)}
        </optgroup>
        {/* how much each run changed vs its reference run, better or worse: what the Metrics diff shows */}
        {new_batch.metrics_with_refs?.size > 0 && <optgroup label="Change vs reference">
          {metrics(new_batch.metrics_with_refs).map(m => <option key={m.key} value={change_key(m.key)}>Change of {m.label}</option>)}
        </optgroup>}
      </HTMLSelect>
      {/* what needs a look first is the point of that order: the other way is only for links */}
      {(by !== 'attention' || order !== 1) && <HTMLSelect
        minimal
        aria-label="Sort order"
        value={order}
        onChange={e => updateSelected({ sort_order: Number(e.target.value) === default_sort_order(by, available_metrics) ? undefined : e.target.value }, { replace: true })}
      >
        <option value={1}>{ascending}</option>
        <option value={-1}>{descending}</option>
      </HTMLSelect>}
    </span>
    {/* the new results are the baseline of several references: there is no single change */}
    {changed_metric(by) !== null && sorts_by_spread(sides) && <span className="qa-runs-toolbar-item">
      by how far apart the results shown are
    </span>}
  </>;
};

const GroupControl = ({ grouping, new_batch }) => {
  const options = group_options(new_batch.outputs);
  const { by, default_by } = grouping;
  // a link's group that these runs don't have: still what's chosen
  const known = by === no_group || by === 'attention' || options.some(option => option.value === by);
  const [metadata, runs] = [options.filter(o => o.is_metadata), options.filter(o => !o.is_metadata)];
  return <label className="qa-runs-toolbar-item">
    Group
    <HTMLSelect
      minimal
      aria-label="Group runs by"
      value={by}
      onChange={e => updateSelected({ group_by: e.target.value === default_by ? undefined : e.target.value }, { replace: true })}
    >
      <option value={no_group}>None</option>
      <option value="attention">What changed</option>
      {runs.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
      {!known && <option value={by}>{by}</option>}
      {metadata.length > 0 && <optgroup label="Input metadata">
        {metadata.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
      </optgroup>}
    </HTMLSelect>
  </label>;
};

// "Regressed" says something about these metrics only: the others can be worse too
const JudgedOn = ({ new_batch, sorting, grouping, available_metrics }) => {
  const keys = new_batch.judged_on ?? [];
  if (keys.length === 0 || (sorting.by !== 'attention' && grouping?.by !== 'attention')) return null;
  const labels = keys.map(key => metric_info(available_metrics, key).label);
  return <Tooltip placement="bottom" content={<span style={{ display: 'block', maxWidth: 360 }}>
    Runs count as regressed, improved or changed by {labels.slice(0, max_judged_labels).join(', ')}{labels.length > max_judged_labels ? ` and ${labels.length - max_judged_labels} more` : ''}. Other metrics can change too: see the Metrics diff.
  </span>}>
    <Button variant="minimal" size="small" className="qa-runs-toolbar-item" data-testid="judged-on" text={`judged on ${labels.length === 1 ? labels[0] : `${labels.length} metrics`}`}/>
  </Tooltip>;
};
const max_judged_labels = 12;

// While a batch runs, the runs hold still: this puts those that finished where they belong
const Reorder = ({ moved, reorder }) => {
  // people who are still at the top of the page have no place to lose
  useEffect(() => { if (moved > 0 && window.scrollY < 50) reorder(); }, [moved, reorder]);
  if (moved === 0) return null;
  return <Tooltip content="These runs finished since the page sorted them: they stayed where you saw them" placement="bottom">
    <Button size="small" variant="outlined" intent={Intent.PRIMARY} icon="sort" onClick={reorder} data-testid="reorder-runs">
      {moved} new result{moved === 1 ? '' : 's'}: reorder
    </Button>
  </Tooltip>;
};

// groups: whether the view shows sections
export const RunsToolbar = ({ groups = false }) => {
  const { sorting, grouping, new_batch, metrics, sides, moved, reorder } = useComparison();
  if (Object.keys(new_batch?.outputs ?? no_outputs).length < 2) return null;
  return <div className="qa-runs-toolbar" role="group" aria-label="Order of the runs">
    <SortControl {...{ sorting, new_batch, sides }} available_metrics={metrics.available_metrics}/>
    <JudgedOn {...{ new_batch, sorting, grouping }} available_metrics={metrics.available_metrics}/>
    {/* tables and logs show no sections, but their runs are in this order: people must see why, and undo it */}
    {(groups || grouping.by !== grouping.default_by) && <GroupControl {...{ grouping, new_batch }}/>}
    <Reorder {...{ moved, reorder }}/>
  </div>;
};
