// The Summary when several references are shown together: a column each
import { useMemo } from "react";
import styled from "styled-components";
import { Classes, Icon } from "@blueprintjs/core";

import { summary_aggregation, aggregation_name } from "../../utils/compare";
import { common_aggregation, summary_cells } from "../../comparison/summary";
import { SideLabel } from "../../components/SideLabel";
import { MetricName } from "../SummaryNotes";
import { is_number } from "../../utils/types";
import { MetricHeader } from "../MetricTag";
import { is_direction_unknown, format_metric } from "../metricFormat";
import { has_target } from "./BoxPlots";
import { NoGeomean, BaselineDelta } from "./MetricSummary";

// The Summary: a table with a row per metric, so that many metrics can be scanned. The number that matters first
// (new's average, or the metric's `aggregation`) and its change, then the reference's, the target, and the runs'
// distribution, each in its column.
export const SummaryTable = styled.table`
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
  & td .aggregation { margin-left: 6px; font-size: 12px; color: var(--qa-text-muted); }
  & td.change { padding-left: 0; }
  & td.target { font-size: 13px; color: var(--qa-text-muted); }
  & td.target .misses { color: var(--qa-text-danger); font-weight: 600; }
  & td.target .other { display: block; max-width: 240px; overflow: hidden; text-overflow: ellipsis; font-size: 12px; }
  & td.target .${Classes.ICON} { margin-right: 4px; vertical-align: -1px; }
  & td.plots { width: 100%; padding-top: 2px; padding-bottom: 2px; }
`;

// Phones: the table scrolls sideways in its box, rather than widening the page
export const SummaryScroll = styled.div`
  overflow-x: auto;
  @media (max-width: 640px) {
    contain: inline-size;
  }
`;

const SidesTable = styled(SummaryTable)`
  width: auto;
  && th, && td { vertical-align: top; }
  && thead th { vertical-align: bottom; }
  && thead th.metric-name { max-width: 170px; }
  & thead small, & td small {
    display: block;
    font-size: 11px;
    font-weight: 400;
    line-height: 16px;
    color: var(--qa-text-muted);
  }
  /* the names stay in view when there are many metrics */
  & tr > :first-child {
    position: sticky;
    left: 0;
    z-index: 1;
    background: var(--qa-surface);
  }
  & tbody tr.is-base > * { background: color-mix(in srgb, var(--side-color) 9%, var(--qa-surface)); }
  & tbody tr.is-base > :first-child { box-shadow: inset 3px 0 0 var(--side-color); }
  & .value { color: var(--qa-text); }
  & .is-best .value { font-weight: 700; }
  & .delta { display: block; font-size: 12px; line-height: 16px; color: var(--qa-text-muted); }
  & .delta.better { color: var(--qa-text-success); }
  & .delta.worse, & td small.is-bad { color: var(--qa-text-danger); }
  & td small.is-partial { color: var(--qa-text-warning); }
`;

// Which of several results is the best? A row per result, a column per metric: the best in bold, the change vs the baseline
// under each number, and what the number hides (comparison/summary.js).
export const SidesSummary = ({ sides, metrics, counts_all }) => {
  const baseline = sides.find(side => side.is_base);
  const cells = useMemo(() => metrics.map(m => summary_cells(sides, m)), [sides, metrics]);
  const aggregation = common_aggregation(metrics);
  const total = sides[0].runs.length;
  const runs = count => `${count} run${count === 1 ? '' : 's'}`;
  return <>
    <p className={Classes.TEXT_MUTED} style={note_style}>
      {aggregation ? `The ${aggregation_name(aggregation)} over each result's runs` : "Over each result's runs"}, the best in bold. Under it, the change vs <b>{baseline.label}</b>, the baseline.
    </p>
    <SummaryScroll><SidesTable aria-label="Summary of the metrics, for each result">
      <thead>
        <tr>
          <th scope="col">Result</th>
          <th scope="col" className="number" title={counts_all ? 'The finished runs of each result' : `The finished runs that match those of ${sides[0].label}`}>Runs</th>
          {metrics.map(m => <th scope="col" key={m.key} className="number metric-name">
            {/* (a guess is said below) */}
            {is_direction_unknown(m) ? <MetricName metric={m}><SummaryMetricName metric={m}/></MetricName> : <SummaryMetricName metric={m}/>}
            <small>{[
              !aggregation && aggregation_name(summary_aggregation(m)),
              has_target(m) ? `target ${m.smaller_is_better ? '≤' : '≥'} ${format_metric(m.target, m)}` : is_direction_unknown(m) ? null : `${m.smaller_is_better ? 'lower' : 'higher'} is better${m.direction_guessed ? ' (a guess)' : ''}`,
            ].filter(Boolean).join(', ')}</small>
          </th>)}
        </tr>
      </thead>
      <tbody>
        {sides.map((side, s) => <tr key={side.key} className={side.is_base ? 'is-base' : undefined} style={{ '--side-color': side.color.css }}>
          <th scope="row">
            <SideLabel color={side.color.css} label={side.label} editable={false}/>
            {side.is_base && <span role="img" aria-label="the baseline" title={`${side.label} is the baseline: the other results are compared to it`} style={{ marginLeft: 6, color: 'var(--side-color)' }}><Icon icon="alignment-bottom" size={11}/></span>}
          </th>
          {side.loading
            ? <td colSpan={metrics.length + 1}><span className={Classes.SKELETON}>Loading the runs of this result</span></td>
            : side.error
              ? <td colSpan={metrics.length + 1} className={Classes.TEXT_MUTED}>Could not load its runs</td>
            : side.counted.length === 0
              ? <td colSpan={metrics.length + 1} className={Classes.TEXT_MUTED}>No finished run matches those of {sides[0].label}</td>
              : <>
                <td className="number">
                  {side.nb_matched < total && !counts_all ? side.nb_matched : side.counted.length}
                  {side.nb_matched < total && <small className="is-partial">{counts_all ? `matches ${side.nb_matched} ` : ''}of {total}</small>}
                </td>
                {metrics.map((m, i) => <SummaryCell key={m.key} cell={cells[i][s]} metric={m} side={side} baseline={baseline} runs={runs} is_partial_side={side.nb_matched < total} counts_all={counts_all}/>)}
              </>}
        </tr>)}
      </tbody>
    </SidesTable></SummaryScroll>
  </>;
};

// (React warns of a `key` among spread props)
const SummaryMetricName = ({ metric: { key: _key, ...metric } }) => <MetricHeader condensed {...metric}/>;

const SummaryCell = ({ cell, metric: m, side, baseline, runs, is_partial_side, counts_all }) => {
  if (cell.count === 0) return <td className="number" aria-label="No value"><span className={Classes.TEXT_MUTED} aria-hidden>–</span></td>;
  return <td className={`number ${cell.is_best ? 'is-best' : ''}`}>
    <span className="value" title={`${m.label}, ${side.label}: ${aggregation_name(summary_aggregation(m))} of ${runs(cell.count)}${cell.is_best ? ', the best' : ''}`}>{is_number(cell.value) ? format_metric(cell.value, m) : <NoGeomean/>}</span>
    {cell.is_best && <span className="qa-sr-only"> (the best)</span>}
    <BaselineDelta cell={cell} metric={m} label={side.label} baseline_label={baseline.label}/>
    {/* the row says it already when its runs are missing for every metric */}
    {cell.is_partial && !is_partial_side && <small className="is-partial">{counts_all ? `matches ${cell.covered} of ${cell.most}` : `over ${runs(cell.count)} only`}</small>}
    {!!cell.worse && <small className="is-bad" title={`On ${runs(cell.worse)}, ${side.label} is worse than ${baseline.label}: the ${aggregation_name(summary_aggregation(m))} doesn't show it`}>{runs(cell.worse)} worse</small>}
    {cell.misses > 0 && <small className="is-bad">{cell.misses} of {cell.count} miss{cell.misses === 1 ? 'es' : ''} the target</small>}
  </td>;
};

const note_style = { margin: '12px 0 0' };
