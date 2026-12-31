import { Fragment, memo, useContext, useDeferredValue, useMemo, useState } from "react";
import {
  Button,
  Classes,
  Icon,
  Intent,
  Switch,
  Tag,
  Tooltip,
} from "@blueprintjs/core";

import { VirtualTbody } from "../components/VirtualTbody";
import { PlatformTag, ConfigurationsTags, RunBadges, RunBadge, MismatchTags, AnnotationsChangedTag } from '../components/tags'
import { RunName, RunOriginsContext, runLabel, runNameShown } from '../components/runNames'
import { metric_formatter, percent_formatter, format_metric, from_text, delta_text, tolerance_text } from "./metricFormat";
import { BaselineDelta } from "./summary/MetricSummary";
import { AddedMetricMark, addedMetricsHint } from "./AddedMetricMark"
import { diff_cell, is_same_value, reads_as_percent, is_absolute } from "../utils/compare"
import { metric_info } from "./metricDefinitions";
import { useLabels, useSides } from "../comparison/useComparison";
import { updateSelected } from "../routing/selection";
import { metric_cells, several_shown, side_runs } from "../comparison/sides"
import { copyWithToast } from "../utils/clipboard"
import { TableArea, Toolbar, Table } from "./metricsTable/styles"
import { TableScroller } from "./metricsTable/TableScroller"
import { kpi_column_stats, diff_column_stats, sides_column_stats, has_changes, format_fixed, target_check } from "./metricsTable/stats"
import { MetricColumnHeader, SortButton, DistributionSummary, ChangesSummary, sort_state, aria_sort, is_direction_unknown, has_target } from "./metricsTable/columns"
import { change_key, changed_metric } from "../selectors/sorting";
import { kpi_tsv, diff_tsv, sides_tsv } from "./metricsTable/tsv"
import { quality_cell, neutral_cell, target_quality, improvement_quality, change_strength } from "./metricsTable/colors"
import { KpiLegend, DiffLegend, SidesLegend } from "./metricsTable/legend"
import { Callout } from "../components/headings";
import { OpenRunButton, useOpenRuns, useRunRow } from "./metricsTable/openRuns";
import { misses_targets, missed_text } from "./missed";
import { MissedTag } from "../components/MissedTags";
import { key_metrics } from "./keyMetrics";
import { compared_run } from "../utils/annotationsChange";
import { is_number } from "../utils/types";


// How values rank among those of a column: 0 for the smallest, 1 for the largest. null if they're all the same.
const lower_bound = (sorted, value, strict) => {
  let low = 0, high = sorted.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (strict ? sorted[mid] < value : sorted[mid] <= value) low = mid + 1;
    else high = mid;
  }
  return low;
};
const ranker = values => {
  const sorted = values.filter(is_number).sort((a, b) => a - b);
  if (sorted.length < 2 || sorted[0] === sorted[sorted.length - 1]) return null;
  return value => {
    const rank = (lower_bound(sorted, value, true) + lower_bound(sorted, value, false) - 1) / 2 / (sorted.length - 1);
    return Math.max(0, Math.min(rank, 1));
  };
};

// A cell without a value: a muted dash, that screen readers read as "No value"
const EmptyCell = () => <td aria-label="No value"><span className="empty" aria-hidden>–</span></td>;

// opens: whether the row opens the run (useOpenRuns)
const RowHeaderCell = ({ output, output_ref, metrics, opens }) => {
  if (output === undefined || output === null)
    return <th scope="row"><span className="qa-sr-only">No run</span></th>
  return (
    <th scope="row"><div className="run-header">
      <RunName output={output} keep_end/>
      <span className="run-tags">
      {/* first: in narrow columns, what comes last is cut */}
      {output.is_failed && <Tag style={{marginRight: '5px'}} intent={Intent.DANGER}>Failed</Tag>}
      <MissedTag output={output} metrics={metrics}/>
      <RunBadges output={output}></RunBadges>
      <PlatformTag platform={output.platform}/>
      <AnnotationsChangedTag output={output} output_ref={output_ref}/>
      <MismatchTags mismatch={output.reference_mismatch} configurations={output.configurations} tuning={output.extra_parameters}/>
      <ConfigurationsTags configurations={output.configurations} tuning={output.extra_parameters} mismatch={output.reference_mismatch}/>
      </span>
      {opens && <OpenRunButton output={output}/>}
    </div></th>
  );
};

// e.g. "-50%", or "-0.39%" for small changes instead of "-0%"
const small_percent_formatter = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 2 });
const format_percent = percent => Math.abs(percent) >= 1 || percent === 0 ? percent_formatter.format(percent) : small_percent_formatter.format(percent);

// labels: what the cells' tooltips call the new and reference runs
// added_new, added_ref: whether scripts added the values after the runs (their `added_metrics` entries)
const ColumnsMetricImprovement = ({ metrics_new, metrics_ref, metric, labels, added_new, added_ref }) => {
  const metric_new = metrics_new?.[metric.key]
  const metric_ref = metrics_ref?.[metric.key]
  if (!metrics_new || metric_new === undefined || metric_new === null)
    return <EmptyCell/>;
  if (!metrics_ref || metric_ref === undefined || metric_ref === null)
    return <EmptyCell/>;

  const is_numeric = !isNaN(metric_new) && !isNaN(metric_ref)
  if (is_numeric) {
    // The same numbers as GET /api/v1/commit/<sha>/compare, see utils/compare.js. Booleans count as 0 and 1
    const { delta, delta_relative, tolerated } = diff_cell(Number(metric_new), Number(metric_ref), metric);
    const title = `${labels[0]}: ${metric_new * metric.scale}${metric.suffix}\n${labels[1]}: ${metric_ref * metric.scale}${metric.suffix}`;
    // nothing to look at: not colored
    if (delta === 0)
      return <td title={title}>
        <span className="same">=</span>
        <AddedMarks added_new={added_new} added_ref={added_ref} metric={metric} labels={labels}/>
      </td>;
    // from 0, the change has no relative size (delta_relative is null): colored like a change of 100%, the way it went
    const strength = delta_relative ?? Math.sign(delta);
    // too small to matter to the project: said, not colored
    const colors = tolerated ? { className: 'tolerated' } : is_direction_unknown(metric)
      ? (Number.isFinite(strength) ? neutral_cell(change_strength(strength)) : {})
      : quality_cell(improvement_quality(strength, metric.smaller_is_better));
    // close to 0, a percentage says nothing: "1.5 (from 0.0003)"
    const change = reads_as_percent(delta_relative) ? `${format_percent(100 * delta_relative)}%` : from_text(metric_ref, metric, { unit: false });
    // native tooltips: tables can have thousands of cells
    return <td {...colors} title={tolerated ? `${title}\nWithin the tolerance of ${tolerance_text(metric)}` : title}>
      <span>{is_absolute(metric) ? delta_text(delta, metric) : <>{metric_formatter(delta * (metric.scale ?? 1), metric)} ({change})</>}</span>
      <AddedMarks added_new={added_new} added_ref={added_ref} metric={metric} labels={labels}/>
    </td>
  } else {
    return <td>
        {is_same_value(metric_new, metric_ref) ? <span className="same">=</span> : <ul>
          <li><RunBadge badge={metric_new}/></li>
          <li><RunBadge badge={metric_ref}/></li>
        </ul>}
      <AddedMarks added_new={added_new} added_ref={added_ref} metric={metric} labels={labels}/>
    </td>
  }
};

// A difference of values that scripts added: the marks say which run's
const AddedMarks = ({ added_new, added_ref, metric, labels }) => <>
  <AddedMetricMark native metric={metric} added={added_new} label={labels[0]}/>
  <AddedMetricMark native metric={metric} added={added_ref} label={labels[1]}/>
</>;

// Colored by how far the value is from the metric's target, else in a neutral hue by how it ranks in the column (`rank`)
// label_new: what the "=" of the reference's cells says it's the same as. added: if a script added the value after the run
// decimals: the column's, so that numbers line up (column_decimals)
const QualityCell = ({ metric_info, metric, metric_ref, rank, label_new, added, decimals }) => {
  if (
    metric_info === undefined ||
    metric === undefined || metric === null
  )
    return <EmptyCell/>;
  const is_numeric = !isNaN(metric)
  const metric_for_display = is_numeric ? metric * metric_info.scale : metric
  let colors = {};
  if (is_numeric && has_target(metric_info) && !is_direction_unknown(metric_info))
    colors = quality_cell(target_quality(metric_info, metric));
  else if (is_number(metric) && rank)
    colors = neutral_cell(rank(metric));
  return (
    <td
      {...colors}
      title={is_numeric ? `${metric_for_display}${metric_info.suffix}` : undefined}
    >
      {is_numeric
        ? (metric_ref === metric ? <span className="same" title={`Same as ${label_new}`}>=</span> : <span>{format_fixed(metric_for_display, decimals, v => metric_formatter(v, metric_info))}</span>)
        : <span><RunBadge badge={metric}/></span>}
      <AddedMetricMark native added={added} metric={metric_info}/>
    </td>
  );
};

// The outputs shown in the tables, and the metrics we can show for them
const useTableData = ({ new_batch, metrics, available_metrics, with_refs_only }) => {
  const outputs = useMemo(() => (new_batch?.filtered?.outputs ?? [])
    .map(id => [id, new_batch.outputs[id]])
    .filter(([, o]) => !o.is_pending && o.output_type !== "optim_iteration"),
  [new_batch]);
  // callers often give us new arrays with the same metrics
  const metrics_key = metrics.join('\n');
  const used_metrics = new_batch?.used_metrics;
  const metrics_with_refs = new_batch?.metrics_with_refs;
  const { metrics_, hidden_count } = useMemo(() => {
    const keys = metrics_key ? metrics_key.split('\n') : key_metrics({ available_metrics }, { used: used_metrics ?? new Set() });
    const shown = keys
      .filter(m => used_metrics?.has(m) && (!with_refs_only || metrics_with_refs?.has(m)))
      .map(m => metric_info(available_metrics, m));
    if (metrics_key)
      return { metrics_: shown, hidden_count: 0 };
    // Without a selection: the declared metrics, and the others while there is room
    const declared = shown.filter(m => m.declared !== false);
    const undeclared = shown.filter(m => m.declared === false).slice(0, Math.max(0, max_default_columns - declared.length));
    const metrics_ = [...declared, ...undeclared];
    return { metrics_, hidden_count: shown.length - metrics_.length };
  }, [metrics_key, available_metrics, used_metrics, metrics_with_refs, with_refs_only]);
  // e.g. "3 runs have values added by scripts", in the metrics' headers
  const added_hints = useMemo(() => Object.fromEntries(metrics_
    .map(m => [m.key, addedMetricsHint(outputs.map(([, o]) => o), m.key)])
    .filter(([, hint]) => hint)),
  [metrics_, outputs]);
  return { outputs, metrics_, hidden_count, added_hints };
};

// Runs can have hundreds of metrics
const max_default_columns = 20;

const HiddenMetrics = ({ count, shown }) => count > 0 && <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>
  {shown} of {shown + count} metrics. Pick others above.
</p>;

// Instead of a table with headers only
const NoRuns = ({ new_batch }) => {
  const is_filtered = Object.keys(new_batch.outputs).length > (new_batch.filtered?.outputs?.length ?? 0);
  return <Callout icon={is_filtered ? "filter" : "inbox"}>
    {is_filtered
      ? <><span>No finished run matches the filter.</span>{' '}
        <Button size="small" variant="minimal" intent={Intent.PRIMARY} text="Clear the filter" onClick={() => updateSelected({ filter_batch_new: undefined })}/></>
      : <><span>No finished run yet.</span> <span className={Classes.TEXT_MUTED}>Runs show up here when they finish.</span></>}
  </Callout>;
};

// The metric picker (`input`), with the table's actions on its right
const TableToolbar = ({ input, children }) => <Toolbar>
  {input && <div className="input">{input}</div>}
  <div className="actions">{children}</div>
</Toolbar>;

// The table as tab-separated values, for spreadsheets. tsv(): computed on click, it can have thousands of rows
const CopyButton = ({ tsv, count }) => <Button
  size="small"
  variant="minimal"
  icon="clipboard"
  text="Copy"
  title="Copy the table, to paste in a spreadsheet (tab-separated values)"
  onClick={() => copyWithToast(tsv(), { what: `the table (${count} run${count === 1 ? '' : 's'})` })}
/>;

// The runs' names in copies, as the table shows them: e.g. after their batch
const useRunNames = () => {
  const origins = useContext(RunOriginsContext);
  return output => runLabel(output, runNameShown(output, origins));
};

// The header over the runs: sorts them by name. shown/total: how many runs the table shows, e.g. "5 of 20 runs"
const runs_header_cells = ({ sorting, onSort, shown, total, failed, missed }) => {
  const order = onSort ? sort_state(sorting, 'test_input_path') : null;
  return {
    name: <th scope="col" aria-sort={aria_sort(order)} className={order !== null ? 'sorted' : undefined}>
      {!onSort && <span className="qa-sr-only">Run</span>}
      {onSort && <Tooltip placement="top" hoverOpenDelay={250} content="Sort the runs by name">
        <SortButton sort_key="test_input_path" sorting={sorting} onSort={onSort}><span className="run-label">Run</span></SortButton>
      </Tooltip>}
    </th>,
    count: <th scope="col">
      <span className={Classes.TEXT_MUTED}>
        {shown === total ? '' : `${shown} of `}{total} run{total === 1 ? '' : 's'}{failed > 0 ? `, ${failed} failed` : ''}{missed > 0 ? `, ${missed_text(missed)}` : ''}
      </span>
    </th>,
  };
};

// Highlights the sorted column, under the cells that have no color
const ColumnGroup = ({ metrics, spans, sorted_key }) => <colgroup>
  <col/>
  {metrics.map(m => <col key={m.key} span={spans?.(m) ?? 1} className={m.key === sorted_key ? 'sorted' : undefined}/>)}
</colgroup>;


const CompareRow = memo(({ output, output_ref, metrics, index, measure, labels, opens }) =>
  <tr data-index={index} ref={measure} data-failed={output.is_failed ? '' : undefined} {...useRunRow(output, opens)}>
    <RowHeaderCell output={output} output_ref={output_ref} metrics={metrics} opens={opens} />
    {metrics.map(m => (
      <ColumnsMetricImprovement
        key={m.key}
        metric={m}
        metrics_new={output.metrics}
        metrics_ref={compared_run(output, output_ref)?.metrics}
        labels={labels}
        added_new={output.added_metrics?.[m.key]}
        added_ref={output_ref?.added_metrics?.[m.key]}
      />
    ))}
  </tr>
);

// The columns' summaries, by metric. Sorting gives us new outputs with the same numbers: the rows show first, in their
// new order, then the summaries are computed again (about 50ms for 5,000 runs and 30 metrics)
const useColumnStats = (column_stats, outputs, ref_batch, metrics) => {
  const deferred_outputs = useDeferredValue(outputs);
  const deferred_ref = useDeferredValue(ref_batch);
  return useMemo(
    () => Object.fromEntries(metrics.map(m => [m.key, column_stats(deferred_outputs, deferred_ref, m)])),
    [column_stats, deferred_outputs, deferred_ref, metrics],
  );
};

const no_metrics = [];
const no_metrics_object = {};
const no_refs = new Set();
// labels: what the columns call the new and reference results, [new, reference], by default the page's (useLabels)
const useTableLabels = labels => {
  const page = useLabels();
  return useMemo(() => labels ?? [page.new, page.reference], [labels, page]);
};

// sorting: how the runs are sorted, { by, order, default_by } (useComparison().sorting)
// onSort({ by, order }): clicking headers sorts the runs. Without it, headers don't sort.
// stickyTop: the height of the page's fixed headers, in pixels: the table's header stays under them. Without it, it scrolls away.
const TableCompare = ({
  new_batch,
  ref_batch,
  metrics = no_metrics,
  available_metrics = no_metrics_object,
  input,
  labels: labels_,
  sorting,
  onSort,
  stickyTop,
}) => {
  const labels = useTableLabels(labels_);
  const { outputs, metrics_, hidden_count, added_hints } = useTableData({ new_batch, metrics, available_metrics, with_refs_only: true });
  const [only_changed, setOnlyChanged] = useState(false);
  const stats = useColumnStats(diff_column_stats, outputs, ref_batch, metrics_);
  const changed_outputs = useMemo(
    () => only_changed ? outputs.filter(([, o]) => has_changes(o, ref_batch?.outputs?.[o.reference_id], metrics_)) : outputs,
    [only_changed, outputs, ref_batch, metrics_],
  );
  const open_runs = useOpenRuns({ outputs: changed_outputs, stickyTop });
  const name = useRunNames();
  if (new_batch === undefined || new_batch === null || new_batch.outputs === undefined || new_batch.outputs === null) return <span />;
  const [label_new, label_ref] = labels;

  if (outputs.length === 0)
    return <TableArea>{input}<NoRuns new_batch={new_batch}/></TableArea>;
  // metrics are compared only when runs have a matching reference run
  if (metrics_.length === 0)
    return <TableArea>
      {input}
      <Callout icon="comparison" intent={Intent.WARNING} title="No metric to compare">
        {new_batch.metrics_with_refs?.size > 0
          ? "The reference runs don't have the metrics you picked. Pick other metrics above."
          : "The reference has no matching runs. Pick another reference in the second navbar."}
      </Callout>
    </TableArea>;

  // the column sorted: by its change, or by its values, e.g. sorted from the Metrics table
  const diff_sorted_key = changed_metric(sorting?.by) ?? sorting?.by;
  const runs = runs_header_cells({ sorting, onSort, shown: changed_outputs.length, total: outputs.length, failed: outputs.filter(([, o]) => o.is_failed).length, missed: outputs.filter(([, o]) => misses_targets(o)).length });
  const tsv = () => diff_tsv({
    rows: changed_outputs.map(([, output]) => ({ output, output_ref: ref_batch?.outputs?.[output.reference_id] })),
    metrics: metrics_,
    labels,
    name,
  });
  return (
    <TableArea>
      <TableToolbar input={input}>
        <Switch
          checked={only_changed}
          onChange={e => setOnlyChanged(e.target.checked)}
          label="Only runs that changed"
          title="Hide the runs whose metrics are the same as their reference run's"
        />
        <CopyButton tsv={tsv} count={changed_outputs.length}/>
      </TableToolbar>
      <HiddenMetrics count={hidden_count} shown={metrics_.length}/>
      <DiffLegend metrics={metrics_} label_ref={label_ref}/>
      <TableScroller stickyTop={stickyTop} label="Metrics diff">
        <Table compact {...open_runs.table_props}>
          <ColumnGroup metrics={metrics_} sorted_key={onSort ? diff_sorted_key : undefined}/>
          <thead>
            <tr className="stick">
              {runs.name}
              {metrics_.map(m => (
                <MetricColumnHeader
                  key={m.key}
                  metric={m}
                  sorting={sorting}
                  onSort={onSort}
                  sort_key={change_key(m.key)}
                  hint={added_hints[m.key]}
                  sorts_by="the size of the relative change, better or worse. Runs without a reference value come last"
                />
              ))}
            </tr>
            <tr className="stick stick-last">
              {runs.count}
              {metrics_.map(m => (
                <th scope="col" key={m.key} aria-label={`${label_new} − ${label_ref}`} className={onSort && diff_sorted_key === m.key ? 'sorted' : undefined}>
                  <Tooltip placement="top" content={is_direction_unknown(m)
                    ? "Difference with the matching reference run (relative change). The darker, the larger the change: QA-Board doesn't know which way is better."
                    : "Difference with the matching reference run (relative change). Green is better, red is worse."}>
                    <span className={Classes.TEXT_MUTED}>{label_new} − {label_ref}</span>
                  </Tooltip>
                </th>
              ))}
            </tr>
            <tr className="summary-row">
              <th scope="row" title="How many runs changed vs their reference run. Hover a summary for the numbers.">Changes</th>
              {metrics_.map(m => <ChangesSummary key={m.key} changes={stats[m.key].changes} metric={m}/>)}
            </tr>
          </thead>
          {changed_outputs.length === 0
            ? <tbody><tr><td colSpan={metrics_.length + 1} style={{ textAlign: 'left' }} className={Classes.TEXT_MUTED}>
              None of the runs changed: their metrics are the same as their reference run's.{' '}
              <Button variant="minimal" size="small" text="Show all runs" onClick={() => setOnlyChanged(false)}/>
            </td></tr></tbody>
            : <VirtualTbody reach={open_runs.reach} items={changed_outputs} renderRow={([id, output], index, measure) =>
              <CompareRow key={id} index={index} measure={measure} output={output} output_ref={ref_batch?.outputs?.[output.reference_id]} metrics={metrics_} labels={labels} opens={open_runs.opens}/>
            }/>}
        </Table>
      </TableScroller>
    </TableArea>
  );
};


const KpiRow = memo(({ output, output_ref, metrics, metrics_with_refs, rankers, decimals, index, measure, label_new, opens }) =>
  <tr data-index={index} ref={measure} data-failed={output.is_failed ? '' : undefined} {...useRunRow(output, opens)}>
    <RowHeaderCell output={output} output_ref={output_ref} metrics={metrics} opens={opens} />
    {metrics.map(m => (
      <Fragment key={m.key}>
        <QualityCell metric_info={m} metric={output.metrics[m.key]} rank={rankers[m.key]} added={output.added_metrics?.[m.key]} decimals={decimals[m.key]}/>
        {metrics_with_refs.has(m.key) && <QualityCell metric_info={m} metric={output_ref?.metrics?.[m.key]} metric_ref={output.metrics[m.key]} rank={rankers[m.key]} label_new={label_new} added={output_ref?.added_metrics?.[m.key]} decimals={decimals[m.key]}/>}
      </Fragment>
    ))}
  </tr>
);

// The Metrics table with 2 references or more shown: each metric has a column per result, in the header's order and
// colors. The baseline's column is tinted, the other cells say their change vs the baseline, the best value of a run is bold.
const side_class = (side, index, extra) => ['side-cell', index === 0 && 'side-first', side.is_base && 'side-base', extra].filter(Boolean).join(' ');
// the baseline's cells are tinted with its color
const base_style = side => side.is_base ? { '--side-color': side.color.css } : undefined;
const SideCell = ({ cell, side, index, metric, decimals, baseline_label }) => {
  const { value, is_best } = cell;
  if (value === undefined || value === null)
    return <td className={side_class(side, index)} style={base_style(side)} aria-label="No value"><span className="empty" aria-hidden>–</span></td>;
  return <td className={side_class(side, index, is_best && 'best')} style={base_style(side)} title={is_number(value) ? `${side.label}: ${value * (metric.scale ?? 1)}${metric.suffix}` : undefined}>
    <span className="value">{is_number(value) ? format_metric(value, metric, { decimals, unit: false }) : <RunBadge badge={value}/>}</span>
    <BaselineDelta cell={cell} metric={metric} label={side.label} baseline_label={baseline_label}/>
  </td>;
};

const SidesRow = memo(({ output, output_ref, runs, metrics, decimals, baseline_label, index, measure, opens }) =>
  <tr data-index={index} ref={measure} data-failed={output.is_failed ? '' : undefined} {...useRunRow(output, opens)}>
    <RowHeaderCell output={output} output_ref={output_ref} metrics={metrics} opens={opens} />
    {metrics.map(m => {
      const cells = metric_cells(runs, m);
      return runs.map((run, i) => <SideCell key={`${m.key} ${run.key}`} cell={cells[i]} side={run} index={i} metric={m} decimals={decimals[m.key]} baseline_label={baseline_label}/>);
    })}
  </tr>
);

const TableSides = ({ sides, ref_batch, outputs, metrics_, hidden_count, added_hints, input, sorting, onSort, stickyTop }) => {
  // each run's sides' runs, found once for the rows, the summaries and the copy
  const rows = useMemo(
    () => outputs.map(([id, output]) => ({ id, output, runs: side_runs(sides, output, ref_batch?.outputs?.[output.reference_id]) })),
    [outputs, sides, ref_batch],
  );
  // sorting gives new rows with the same numbers: they show first, then the summaries are computed again
  const deferred_rows = useDeferredValue(rows);
  const stats = useMemo(() => {
    const runs = deferred_rows.map(row => row.runs);
    return Object.fromEntries(metrics_.map(m => [m.key, sides_column_stats(runs, sides.length, m)]));
  }, [deferred_rows, sides, metrics_]);
  const decimals = useMemo(() => Object.fromEntries(Object.entries(stats).map(([key, s]) => [key, s.decimals])), [stats]);
  const open_runs = useOpenRuns({ outputs, stickyTop });
  const name = useRunNames();
  const base = sides.find(side => side.is_base);
  const runs_header = runs_header_cells({ sorting, onSort, shown: outputs.length, total: outputs.length, failed: outputs.filter(([, o]) => o.is_failed).length, missed: outputs.filter(([, o]) => misses_targets(o)).length });
  const sorted_key = onSort ? sorting?.by : undefined;
  const side_style = side => ({ '--side-color': side.color.css });
  return (
    <TableArea>
      <TableToolbar input={input}>
        <CopyButton tsv={() => sides_tsv({ rows, metrics: metrics_, sides, name })} count={rows.length}/>
      </TableToolbar>
      <HiddenMetrics count={hidden_count} shown={metrics_.length}/>
      <SidesLegend baseline_label={base.label}/>
      <TableScroller stickyTop={stickyTop} label="Metrics table">
        <Table compact {...open_runs.table_props}>
          <ColumnGroup metrics={metrics_} spans={() => sides.length} sorted_key={sorted_key}/>
          <thead>
            <tr className="stick">
              {runs_header.name}
              {metrics_.map(m => (
                <MetricColumnHeader
                  key={m.key}
                  metric={m}
                  colSpan={sides.length}
                  sorting={sorting}
                  onSort={onSort}
                  hint={[
                    `A column per result shown. Under each value, its change vs ${base.label}, the baseline. Each run's best value is bold.`,
                    added_hints[m.key],
                  ].filter(Boolean).join(' ')}
                  sorts_by={`the ${sides[0].label} runs' values`}
                  note={`Δ vs ${base.label}`}
                />
              ))}
            </tr>
            <tr className="stick stick-last">
              {runs_header.count}
              {metrics_.map(m => sides.map((side, i) =>
                <th scope="col" key={`${m.key} ${side.key}`} className={['side-header', i === 0 && 'side-first', side.is_base && 'side-base'].filter(Boolean).join(' ')} style={side_style(side)} title={side.is_base ? `${side.label} is the baseline: the other results are compared to it` : undefined}>
                  <span className="dot" aria-hidden/>{side.label}{side.is_base && <Icon icon="alignment-bottom" size={10} style={{ marginLeft: 4 }} aria-label="the baseline"/>}
                </th>
              ))}
            </tr>
            <tr className="summary-row">
              <th scope="row" title="Each column's distribution (the line is the median), and how many runs meet the target. Hover a summary for the numbers.">Summary</th>
              {metrics_.map(m => {
                const meets = target_check(m);
                return sides.map((side, i) => <DistributionSummary key={`${m.key} ${side.key}`} stats={stats[m.key].sides[i]} metric={m} side={side.label} decimals={decimals[m.key]} meets={meets}/>);
              })}
            </tr>
          </thead>
          <VirtualTbody reach={open_runs.reach} items={rows} renderRow={(row, index, measure) =>
            <SidesRow key={row.id} index={index} measure={measure} output={row.output} runs={row.runs} metrics={metrics_} decimals={decimals} baseline_label={base.label} opens={open_runs.opens}/>
          }/>
        </Table>
      </TableScroller>
    </TableArea>
  );
};

// sorting, onSort, stickyTop: like TableCompare's
// sides: the results shown, by default the page's (useSides). With 2 references or more, a column per result.
// hide_reference: a column per metric instead of two, for the new runs. Not with several references: people uncheck them.
const TableKpi = ({
  sides: sides_,
  hide_reference = false,
  new_batch,
  ref_batch,
  metrics = no_metrics,
  available_metrics = no_metrics_object,
  input,
  labels: labels_,
  sorting,
  onSort,
  stickyTop,
}) => {
  const labels = useTableLabels(labels_);
  const { outputs, metrics_, hidden_count, added_hints } = useTableData({ new_batch, metrics, available_metrics, with_refs_only: false });
  const page_sides = useSides();
  const sides = sides_ ?? page_sides;
  // Metrics we can't color by their target are shaded by how values rank among the new runs'
  const rankers = useMemo(() => Object.fromEntries(metrics_
    .filter(m => !has_target(m) || is_direction_unknown(m))
    .map(m => [m.key, ranker(outputs.map(([, o]) => o.metrics?.[m.key]))])),
  [metrics_, outputs]);
  const stats = useColumnStats(kpi_column_stats, outputs, ref_batch, metrics_);
  const decimals = useMemo(() => Object.fromEntries(Object.entries(stats).map(([key, s]) => [key, s.decimals])), [stats]);
  // with several references, TableSides opens them
  const open_runs = useOpenRuns({ outputs, stickyTop, enabled: !several_shown(sides) });
  const name = useRunNames();
  if (new_batch?.outputs === undefined || new_batch?.outputs === null) return <span />;
  const [label_new, label_ref] = labels;
  if (outputs.length === 0)
    return <TableArea>{input}<NoRuns new_batch={new_batch}/></TableArea>;
  if (several_shown(sides))
    return <TableSides {...{ sides, ref_batch, outputs, metrics_, hidden_count, added_hints, input, sorting, onSort, stickyTop }}/>;
  const with_refs = hide_reference ? no_refs : new_batch.metrics_with_refs ?? no_refs;
  const runs = runs_header_cells({ sorting, onSort, shown: outputs.length, total: outputs.length, failed: outputs.filter(([, o]) => o.is_failed).length, missed: outputs.filter(([, o]) => misses_targets(o)).length });
  const tsv = () => kpi_tsv({
    rows: outputs.map(([, output]) => ({ output, output_ref: ref_batch?.outputs?.[output.reference_id] })),
    metrics: metrics_,
    with_refs,
    labels,
    name,
  });
  const sorted_key = onSort ? sorting?.by : undefined;
  return (
    <TableArea>
      <TableToolbar input={input}>
        <CopyButton tsv={tsv} count={outputs.length}/>
      </TableToolbar>
      <HiddenMetrics count={hidden_count} shown={metrics_.length}/>
      <KpiLegend metrics={metrics_} rankers={rankers} with_refs={metrics_.some(m => with_refs.has(m.key))} label_new={label_new}/>
      <TableScroller stickyTop={stickyTop} label="Metrics table">
        <Table compact {...open_runs.table_props}>
          <ColumnGroup metrics={metrics_} spans={m => with_refs.has(m.key) ? 2 : 1} sorted_key={sorted_key}/>
          <thead>
            <tr className="stick">
              {runs.name}
              {metrics_.map(m => (
                <MetricColumnHeader
                  key={m.key}
                  metric={m}
                  colSpan={with_refs.has(m.key) ? 2 : 1}
                  sorting={sorting}
                  onSort={onSort}
                  hint={[
                    rankers[m.key] && "Cells are darker for larger values, compared with the other runs.",
                    added_hints[m.key],
                  ].filter(Boolean).join(' ') || undefined}
                  target_hint={is_direction_unknown(m) ? undefined : "Cells are green when runs meet it, red when they don't"}
                  sorts_by={with_refs.has(m.key) ? `the ${label_new} runs' values` : undefined}
                />
              ))}
            </tr>
            <tr className="stick stick-last">
              {runs.count}
              {/* a cell per column of the rows below: metrics without references have one, empty */}
              {metrics_.map(m => {
                const sorted = m.key === sorted_key ? 'sorted' : undefined;
                return <Fragment key={m.key}>
                  {with_refs.has(m.key) ? <>
                    <th scope="col" className={sorted}>{label_new}</th>
                    <th scope="col" className={sorted}><span className={Classes.TEXT_MUTED}>{label_ref}</span></th>
                  </> : <th scope="col" className={sorted}><span className="qa-sr-only">{label_new}</span></th>}
                </Fragment>;
              })}
            </tr>
            <tr className="summary-row">
              <th scope="row" title="Each column's distribution (the line is the median), and how many runs meet the target. Hover a summary for the numbers.">Summary</th>
              {metrics_.map(m => {
                const meets = target_check(m);
                return <Fragment key={m.key}>
                  <DistributionSummary stats={stats[m.key].new} metric={m} side={with_refs.has(m.key) ? label_new : undefined} decimals={decimals[m.key]} meets={meets}/>
                  {with_refs.has(m.key) && <DistributionSummary stats={stats[m.key].ref} metric={m} side={label_ref} decimals={decimals[m.key]} meets={meets}/>}
                </Fragment>;
              })}
            </tr>
          </thead>
          <VirtualTbody reach={open_runs.reach} items={outputs} renderRow={([id, output], index, measure) =>
            <KpiRow key={id} index={index} measure={measure} output={output} output_ref={ref_batch?.outputs?.[output.reference_id]} metrics={metrics_} metrics_with_refs={with_refs} rankers={rankers} decimals={decimals} label_new={label_new} opens={open_runs.opens}/>
          }/>
        </Table>
      </TableScroller>
    </TableArea>
  );
};

export { TableKpi, TableCompare };
