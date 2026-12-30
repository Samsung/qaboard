// The Summary of a commit's results: which metrics, and each one's
import { useMemo, useState } from "react";
import styled from "styled-components";
import { Tag, Button, MenuItem, HTMLSelect } from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { plotly_palette } from "../../utils/colors";
import { match_query } from "../../utils/runFilters";
import { metric_info } from "../metricDefinitions";
import { summary_outputs, metric_values, summary_aggregation, metric_changes, aggregation_name, AGGREGATIONS } from "../../utils/compare";
import { useLabels } from "../../comparison/useComparison";
import { useSiteConfig } from "../../hooks/server";
import { unshown_changes } from "../metricsTable/stats";
import { several_shown } from "../../comparison/sides";
import { common_aggregation, summary_sides, uncounted_runs, unmatched_runs } from "../../comparison/summary";
import { NonIdealState } from "../../components/states";
import { ChosenMetrics, CountedRuns, FailedRuns, MixedParameters, NotComparable, parameter_sets } from "../SummaryNotes";
import { chosen_metrics, key_metrics } from "../keyMetrics";
import { is_number } from "../../utils/types";
import { MetricHeader } from "../MetricTag";
import { has_target } from "./BoxPlots";
import { hidden_changes_of, HiddenChanges } from "./HiddenChanges";
import { MetricSummary, capitalized } from "./MetricSummary";
import { SidesSummary, SummaryScroll, SummaryTable } from "./SidesSummary";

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
// unrelated_reference: the reference ran none of the inputs. onCompareSets(): opens what compares the parameter sets
export const MetricsSummary = ({ new_batch, ref_batch, breakdown_by_tag, metrics, selected_metrics: selected_metrics_, labels: labels_, sides, counts_all: counts_all_ = false, onCountsAll, count_failed: count_failed_, onCountFailed, aggregation: aggregation_, onAggregation, unrelated_reference = false, onCompareSets }) => {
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
  // the new runs with a reference run about another area or with other annotations. A line of its own says how many, for both sides
  const not_comparable = useMemo(() => {
    const added_up = new Set(summary.added_up);
    return breakdown_by_tag || several ? [] : outputs_new.filter(output => !added_up.has(output));
  }, [breakdown_by_tag, several, outputs_new, summary]);
  const refs_not_comparable = new Set(not_comparable.map(output => output.reference_id));
  const nb_others = counts_all ? others.length : others.filter(run => !refs_not_comparable.has(run.id)).length;
  const not_matched = several
    ? several.filter(side => side.nb_others > 0).map(side => ({ label: side.label, count: side.nb_others }))
    : nb_others > 0 ? [{ label: labels.reference, count: nb_others }] : [];
  // By default we show the metrics we were given, or the project's: its summary metrics, else those it chose elsewhere.
  // Else the first ones (metrics/keyMetrics.js), and among those as important, those that changed the most vs the reference.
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
  // the averages are over the new runs that have a run in the reference, input by input. Totals are over all of them
  const only_totals = selected_metrics.every(m => summary_aggregation(m) === 'sum');
  const leaves_out_new = !breakdown_by_tag && !several && outputs_ref.length > 0 && !only_totals;
  // (when their reference run failed, the line on failed runs says it)
  const nb_new_alone = leaves_out_new ? summary.added_up.filter(output => { const ref = ref_batch.outputs[output.reference_id]; return !ref || ref.is_pending; }).length : 0;
  const counted_new = useMemo(
    () => leaves_out_new && !counts_all ? outputs_new.filter((_, i) => summary.refs[i]) : outputs_new,
    [leaves_out_new, counts_all, outputs_new, summary],
  );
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

  // only the runs we aggregate: e.g. not after filtering on one configuration
  const is_optimization = !!new_batch?.data?.optimization;
  const mixed = useMemo(
    () => several ? several.map(({ label, counted }) => ({ label, sets: parameter_sets(counted) }))
      : [{ label: labels.new, sets: is_optimization ? 0 : parameter_sets(counted_new) }],
    [several, counted_new, is_optimization, labels.new],
  );

  if (new_batch === null) return <span />;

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
  // when nothing matches the page says it already (matching/UnrelatedReference.jsx). Not once people count all the runs: they can go back
  const shows_counted_runs = !!onCountsAll && !(unrelated_reference && !several && !counts_all);
  // the same columns on every row. Broken down by tag, the reference isn't shown
  const columns = {
    reference: !breakdown_by_tag && counted_ref.length > 0,
    target: selected_metrics.some(has_target),
    aggregation: aggregation === null,
  };
  return (
    <div>
      <ChosenMetrics count={is_automatic && !no_runs_state ? default_keys.length : 0} has_reference={outputs_ref.length > 0}>
        <MetricSelect available_metrics={available_metrics} used_metrics={new_batch.used_metrics} selected={selected_keys} onChange={setSelectedKeys}/>
      </ChosenMetrics>
      {breakdown_by_tag &&
        Object.entries(tags).map(([tag, count], idx) =>
          <Tag style={{ margin: '5px', background: plotly_palette(idx) }} key={tag}>
            {count} @{tag}
          </Tag>
        )}
      {no_runs_state}
      {!no_runs_state && is_automatic && default_keys.length === 0 && selected_metrics.length === 0 && <NoSummaryMetrics/>}
      {!no_runs_state && selected_metrics.length > 0 && <SummaryOptions>
        {!!onAggregation && <AggregationSelect metrics={defined_metrics} value={forced_aggregation} onChange={onAggregation}/>}
        {shows_counted_runs && <CountedRuns
          not_matched={not_matched}
          nb_new_alone={nb_new_alone + (counts_all ? not_comparable.length : 0)}
          can_choose={not_comparable.length > 0}
          new_label={several?.[0].label ?? labels.new}
          reference_label={labels.reference}
          counts_all={counts_all}
          onChange={onCountsAll}
        />}
        {failed_runs}
        {!counts_all && <NotComparable count={not_comparable.length} reference_label={labels.reference}/>}
      </SummaryOptions>}
      {!no_runs_state && selected_metrics.length > 0 && <MixedParameters aggregation={aggregation} sides={mixed} onCompare={onCompareSets}/>}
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
    </div>
  );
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

const SummaryOptions = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  margin: 12px 0;
  &:empty { display: none; }
`;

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

const filterMetric = (query, metric) => match_query(query)(`${metric.key} ${metric.label} ${metric.short_label}`);
const noMetrics = <MenuItem disabled={true} text="No matching metrics." />;

// Picks metrics among those the batch has.
// selected: keys of metrics, onChange(keys). Selected metrics the batch doesn't have stay selected.
export const MetricSelect = ({ available_metrics = {}, used_metrics, selected, onChange }) => {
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

// A side's color in the plots, next to its numbers
const swatch = color => ({ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: color, marginRight: 8, verticalAlign: 'middle' });
