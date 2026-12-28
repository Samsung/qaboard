// On a run card, with 3 results or more shown (the new results and 2 references or more): how they compare.
//   ● new 32.6 +4%   ● develop (baseline) 31.4   ● v2.3 release  no run   ● best AWB 31.7 +1% ≠ config        Details
// One line: each result's main metric, and a warning when its run differs from the new run's or is missing.
// "Details" (or the View options' "Comparison details: Matrices", for all the cards) opens the metrics matrix (values,
// the best in bold, changes vs the baseline) and the settings matrix (what differs between the runs).
// Who is shown, their order, colors and the baseline come from useComparison().sides (./sides.js).
import { memo, useState } from "react";
import styled from "styled-components";
import { Button, Classes, Icon, Tag } from "@blueprintjs/core";

import { SideLabel } from "../components/SideLabel";
import { RunBadge } from "../components/tags";
import { BaselineDelta } from "../metrics/summary/MetricSummary";
import { card_metric_keys, format_metric } from "../metrics/metricFormat";
import { metric_info } from "../metrics/metricDefinitions";
import { usePrefsStore } from "../stores/prefs";
import { useReferencePicker } from "../matching/pickerStore";
import { matrix_rows, metric_cells, settings_matrix, side_runs, side_warning } from "./sides";
import { useHeadingLevel } from "../components/headings";
import { is_number } from "../utils/types";


const Wrap = styled.div`
  margin: 4px 0 8px;
  font-size: 12px;

  .qa-strip {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 2px 14px;
    min-height: 24px;
  }
  .qa-strip-side {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: nowrap;
  }
  .qa-baseline-mark {
    margin-left: 4px;
    color: var(--side-color);
    vertical-align: middle;
  }
  .qa-strip-side .qa-baseline-mark {
    margin-left: 0;
  }
  .qa-delta {
    font-size: 11px;
    color: var(--qa-text-muted);
    font-variant-numeric: tabular-nums;
  }
  .qa-delta.better { color: var(--qa-text-success); }
  .qa-delta.worse { color: var(--qa-text-danger); }
  .qa-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--side-color);
  }
  .qa-number {
    font-variant-numeric: tabular-nums;
  }
  .qa-strip-details {
    margin-left: auto;
  }
  .qa-matrix-title {
    margin: 10px 0 4px;
    font-size: 11px;
    letter-spacing: .5px;
    text-transform: uppercase;
    color: var(--qa-text-muted);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  table {
    border-collapse: collapse;
    max-width: 100%;
  }
  .qa-matrix-scroll {
    overflow-x: auto;
  }
  th, td {
    padding: 4px 10px;
    border-bottom: 1px solid var(--qa-border);
    vertical-align: top;
    white-space: nowrap;
  }
  thead th {
    font-weight: 600;
    vertical-align: bottom;
    text-align: right;
  }
  thead th:first-child, tbody th {
    text-align: left;
    font-weight: 400;
  }
  thead th small {
    display: block;
    font-weight: 400;
    color: var(--qa-text-muted);
  }
  td.qa-metric {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  td.qa-metric .qa-delta {
    display: block;
  }
  .is-best .qa-value {
    font-weight: 700;
  }
  /* the base: its row, or its column, tinted with its color like its row in the header */
  tr.is-base > *, td.is-base, th.is-base {
    background: color-mix(in srgb, var(--side-color) 9%, transparent);
  }
  tr.is-base > :first-child {
    box-shadow: inset 3px 0 0 var(--side-color);
  }
  thead th.is-base {
    box-shadow: inset 0 3px 0 var(--side-color);
  }
  td.qa-setting {
    font-family: monospace;
    max-width: 320px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  td.qa-setting.differs {
    background: color-mix(in srgb, #c87619 16%, transparent);
    font-weight: 600;
  }
  td.qa-no-run {
    font-style: italic;
    color: var(--qa-text-muted);
  }
`;

const side_style = side => ({ '--side-color': side.color.css });
const Side = ({ side }) => <SideLabel color={side.color.css} label={side.label} editable={false}/>;

const direction_text = metric => metric.smaller_is_better === null || metric.smaller_is_better === undefined
  ? null
  : `${metric.smaller_is_better ? 'lower' : 'higher'} is better${metric.direction_guessed ? ' (a guess)' : ''}`;
// The baseline's icon, after its name
const BaselineMark = ({ side }) => side.is_base
  ? <span className="qa-baseline-mark" role="img" aria-label="the baseline" title={`${side.label} is the baseline: the other results are compared to it`}><Icon icon="alignment-bottom" size={10}/></span>
  : null;

// One line: each result's value of the card's first metric with its change vs the baseline, and what's wrong with its run
export const SidesStrip = ({ runs, metric }) => {
  const cells = metric ? metric_cells(runs, metric) : [];
  const baseline = runs.find(run => run.is_base);
  return <>
    {metric && <Tag minimal round title={`Each result's ${metric.label}, and its change vs ${baseline.label}, the baseline`}>{metric.short_label ?? metric.label}</Tag>}
    {runs.map((run, index) => {
      const warning = side_warning(run);
      return <span key={run.key} className="qa-strip-side" style={side_style(run)} data-side={run.key}>
        <span className="qa-dot" aria-hidden/>
        <span className="qa-strip-name">{run.label}</span>
        <BaselineMark side={run}/>
        {metric && run.output && <span className="qa-number">{is_number(cells[index].value) ? format_metric(cells[index].value, metric, { unit: false }) : '–'}</span>}
        {metric && <BaselineDelta cell={cells[index]} metric={metric} label={run.label} baseline_label={baseline.label} className="qa-delta"/>}
        {warning && <Tag minimal intent="warning" className="qa-strip-warning">{warning}</Tag>}
      </span>;
    })}
  </>;
};

// in_baseline_column: with a row per metric, the cells of the baseline's column are tinted
const MetricCell = ({ cell, metric, run, baseline, in_baseline_column = false }) => {
  const { value, is_best } = cell;
  const style = in_baseline_column ? side_style(run) : undefined;
  if (value === undefined || value === null)
    return <td className={`qa-metric ${in_baseline_column ? 'is-base' : ''}`} style={style} aria-label="No value"><span className={Classes.TEXT_MUTED} aria-hidden>–</span></td>;
  return <td className={['qa-metric', in_baseline_column && 'is-base', is_best && 'is-best'].filter(Boolean).join(' ')} style={style}>
    <span className="qa-value">{is_number(value) ? format_metric(value, metric) : <RunBadge badge={value}/>}</span>
    <BaselineDelta cell={cell} metric={metric} label={run.label} baseline_label={baseline.label} className="qa-delta"/>
  </td>;
};

// Values first, the best in bold; changes are relative to the baseline, under each value
// layout: 'auto' | 'results' | 'metrics' (see matrix_rows)
export const MetricsMatrix = ({ runs, metrics, layout = 'auto' }) => {
  const cells = metrics.map(metric => metric_cells(runs, metric));
  const baseline = runs.find(run => run.is_base);
  const metric_header = metric => <>{metric.short_label ?? metric.label}{direction_text(metric) && <small>{direction_text(metric)}</small>}</>;
  if (matrix_rows(layout, runs.length, metrics.length) === 'results')
    return <table className="qa-metrics-matrix" data-rows="results">
      <thead><tr>
        <th scope="col"><span className="qa-sr-only">Result</span></th>
        {metrics.map(metric => <th scope="col" key={metric.key} title={metric.description}>{metric_header(metric)}</th>)}
      </tr></thead>
      <tbody>
        {runs.map((run, r) => <tr key={run.key} className={run.is_base ? 'is-base' : undefined} style={side_style(run)}>
          <th scope="row"><Side side={run}/><BaselineMark side={run}/></th>
          {metrics.map((metric, m) => <MetricCell key={metric.key} cell={cells[m][r]} metric={metric} run={run} baseline={baseline}/>)}
        </tr>)}
      </tbody>
    </table>;
  return <table className="qa-metrics-matrix" data-rows="metrics">
    <thead><tr>
      <th scope="col"><span className="qa-sr-only">Metric</span></th>
      {runs.map(run => <th scope="col" key={run.key} className={run.is_base ? 'is-base' : undefined} style={side_style(run)}><Side side={run}/><BaselineMark side={run}/></th>)}
    </tr></thead>
    <tbody>
      {metrics.map((metric, m) => <tr key={metric.key}>
        <th scope="row" title={metric.description}>{metric.short_label ?? metric.label}{direction_text(metric) && <small className={Classes.TEXT_MUTED}> {direction_text(metric)}</small>}</th>
        {runs.map((run, r) => <MetricCell key={run.key} cell={cells[m][r]} metric={metric} run={run} baseline={baseline} in_baseline_column={run.is_base}/>)}
      </tr>)}
    </tbody>
  </table>;
};

// What each result ran, where they differ. onPick: opens the picker of the reference compared's run.
export const SettingsMatrix = ({ runs, onPick }) => {
  const { columns, rows } = settings_matrix(runs);
  const all_run = rows.every(row => row.cells);
  if (columns.length === 0 && all_run)
    return <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>Every result ran the same input, with the same settings.</p>;
  return <table className="qa-settings-matrix">
    <thead><tr>
      <th scope="col"><span className="qa-sr-only">Result</span></th>
      {columns.map(column => <th scope="col" key={column.key} style={{ textAlign: 'left' }}>{column.label}</th>)}
      <th scope="col"><span className="qa-sr-only">Run compared</span></th>
    </tr></thead>
    <tbody>
      {rows.map(row => <tr key={row.key} className={row.is_base ? 'is-base' : undefined} style={side_style(row)}>
        <th scope="row"><Side side={row}/><BaselineMark side={row}/></th>
        {row.cells
          ? row.cells.map((cell, index) => <td key={columns[index].key} className={`qa-setting ${cell.differs ? 'differs' : ''}`} title={cell.text}>{cell.text || <span className={Classes.TEXT_MUTED}>–</span>}</td>)
          : <td className="qa-no-run" colSpan={columns.length}>{row.loading ? 'Loading its runs…' : 'No run for this input'}</td>}
        <td>
          {side_warning(row) && row.output && <Tag minimal intent="warning" style={{ marginRight: 6 }}>{side_warning(row)}</Tag>}
          {row.is_compared && onPick && <Button size="small" variant="minimal" intent="primary" onClick={onPick} style={{ minHeight: 18, fontSize: 12 }}>Pick {row.label}'s run…</Button>}
        </td>
      </tr>)}
    </tbody>
  </table>;
};


// sides: useComparison().sides, output_ref: the run of the reference compared
// metrics: the page's (metrics/keyMetrics.js picks those shown)
export const RunComparison = memo(function RunComparison({ sides, output_new, output_ref, metrics }) {
  const details = usePrefsStore(state => state.comparisonDetails);
  // the matrices' titles, under the run's name (they look the same at any level)
  const Title = `h${Math.min(useHeadingLevel(), 6)}`;
  const layout = usePrefsStore(state => state.metricsMatrixLayout);
  const setLayout = usePrefsStore(state => state.setMetricsMatrixLayout);
  const openPicker = useReferencePicker(state => state.open);
  // this card's own choice, until the View options change all the cards
  const [own, setOwn] = useState(null);
  const expanded = own?.details === details ? own.expanded : details === 'matrices';

  const runs = side_runs(sides, output_new, output_ref);
  const { available_metrics } = metrics ?? {};
  const keys = card_metric_keys(metrics, output_new.metrics ?? {})
    .filter(key => key !== 'is_failed' && runs.some(run => run.output?.metrics?.[key] !== undefined));
  const shown_metrics = keys.map(key => metric_info(available_metrics, key));
  const rows = matrix_rows(layout, runs.length, shown_metrics.length);

  return <Wrap className="qa-run-comparison">
    <div className="qa-strip">
      <SidesStrip runs={runs} metric={shown_metrics[0]}/>
      <Button
        className="qa-strip-details" size="small" variant="minimal" intent="primary"
        aria-expanded={expanded}
        endIcon={expanded ? 'chevron-up' : 'chevron-down'}
        onClick={() => setOwn({ details, expanded: !expanded })}
        title="This run's metrics for every result shown, and the settings that differ between their runs. For all runs: View options → Display"
      >Details</Button>
    </div>
    {expanded && <>
      {shown_metrics.length > 0 && <>
        <Title className="qa-matrix-title">
          Metrics
          <Button
            size="small" variant="minimal" icon="swap-horizontal"
            aria-label={rows === 'results' ? 'Show a row per metric' : 'Show a row per result'}
            title={`${rows === 'results' ? 'A row per result: show a row per metric' : 'A row per metric: show a row per result'}. Remembered for all runs.`}
            onClick={() => setLayout(rows === 'results' ? 'metrics' : 'results')}
          />
        </Title>
        <div className="qa-matrix-scroll"><MetricsMatrix runs={runs} metrics={shown_metrics} layout={layout}/></div>
      </>}
      <Title className="qa-matrix-title">Settings that differ</Title>
      <div className="qa-matrix-scroll"><SettingsMatrix runs={runs} onPick={() => openPicker(output_new.id)}/></div>
    </>}
  </Wrap>;
});
