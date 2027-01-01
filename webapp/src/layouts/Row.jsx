// A run in Rows: one line with its name and settings, what changed, and as many of its main metrics as fit. A list to go
// through, run after run: comparing the values of a metric between runs is what the Metrics table is for.
import { Fragment, memo } from "react";
import { Icon } from "@blueprintjs/core";

import { useIsCurrentRun } from "../routing/currentRun";
import { ref } from "../publicIds";
import { is_running } from "../runs/runStatus";
import { distinctSettings } from "../configurations/tokens";
import { RunName, runLabel, useRunNameShown } from "../components/runNames";
import { mismatch_words } from "../comparison/sides";
import { SortButton } from "../metrics/metricsTable/columns";
import { metric_cell } from "./metrics";
import { OpenButton, Why } from "./parts";
import { RunCover } from "./RunCover";
import styles from "./layouts.module.css";

const side = 72;
const ratio = 3 / 2;

// The names of the metrics, over their columns, that stay in view. Click one to sort by it, like in the metrics tables
export const RowsHeader = ({ metrics, sorting, onSort }) => <div className={styles.rowsHeader} data-metrics-header>
  <span className={styles.metricNames}>{metrics.map(metric => <SortButton
    key={metric.key} sort_key={metric.key} {...{ metric, sorting, onSort }}
    title={onSort ? `${metric.label}: click to sort the runs by it` : metric.label}
  >{metric.short_label}</SortButton>)}</span>
</div>;

const MetricCell = ({ metric, cell, decides }) => cell === null
  ? <span className={styles.metric}/>
  : <span className={styles.metric} title={cell.title} data-decides={decides || undefined}>
    <span className="qa-sr-only">{metric.short_label}</span>
    <span data-misses={cell.misses || undefined}>{cell.value}</span>
    {cell.change !== null && <span data-change data-tone={cell.tone ?? undefined}>{cell.change}</span>}
  </span>;

export const Row = memo(function Row({ list, output, output_ref, attention, in_kind }) {
  const run = ref(output);
  const is_current = useIsCurrentRun(run);
  const reference = list.labels?.reference;
  const icon = output.is_failed ? 'error' : is_running(output) ? 'play' : output.is_pending ? 'time' : null;
  return <li
    className={`qa-kind ${styles.row}`}
    data-kind={attention?.kind}
    data-run={run}
    data-output-id={output.id}
    aria-current={is_current || undefined}
  >
    {list.has_images && <RunCover
      className={styles.thumbnail}
      {...{ output, side, ratio }}
      config={list.config} facts={list.cover_facts} controls={list.controls} views_order={list.views_order} onRegisterOutputOptions={list.onRegisterOutputOptions}
      fallback={icon && <Icon icon={icon} size={14} aria-hidden/>}
    />}
    {/* without the menu of the run's name, that would open over the rows people go through: the pane has it */}
    <span className={styles.rowName} title={[runLabel(output, useRunNameShown(output)), ...distinctSettings(output, list.shared)].join(' · ')}>
      <RunName output={output} hover={false}/>
      {/* not Blueprint's tags: each measures its text, seconds for a thousand rows */}
      {distinctSettings(output, list.shared).map((setting, index) => <Fragment key={index}>{' '}<span className={styles.setting}>{setting}</span></Fragment>)}
      {output.reference_mismatch && <>{' '}<span className={styles.setting} title={`Its run in ${reference ?? 'the reference'}: ${mismatch_words(output.reference_mismatch)}`} data-mismatch>{mismatch_words(output.reference_mismatch)}</span></>}
    </span>
    <Why className={styles.why} more {...{ output, attention, reference, in_kind }} available_metrics={list.available_metrics} shown={list.shown_metrics}/>
    {list.metrics.map(metric => <MetricCell key={metric.key} metric={metric} decides={attention?.change?.key === metric.key} cell={metric_cell(output, output_ref, metric, reference)}/>)}
    <OpenButton output={output} className={styles.rowButton}><Icon icon="drawer-right" size={14} aria-hidden/></OpenButton>
  </li>;
});
