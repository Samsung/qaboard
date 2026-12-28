// How the metrics tables look. `&&`: over Blueprint's table styles.
import styled from "styled-components";
import { Colors, HTMLTable } from "@blueprintjs/core";


// The table's view: the toolbar, notes, and the table. --qa-table-surface is under the header and the first column,
// that stay in view over the other cells.
export const TableArea = styled.div`
  --qa-table-surface: var(--qa-surface);
  display: flex;
  flex-direction: column;
  gap: 12px;
`;

// The metrics picker, with the table's actions on its right
export const Toolbar = styled.div`
  display: flex;
  align-items: flex-start;
  gap: 8px 12px;
  flex-wrap: wrap;
  & > .input {
    flex: 1 1 320px;
    min-width: 0;
  }
  & > .actions {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-left: auto;
    min-height: 30px;
  }
  .bp6-control {
    margin: 0;
  }
`;

// What the cells' colors mean (legend.jsx): one muted line, over the table
export const Legend = styled.p`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 16px;
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--qa-text-muted);
  .item {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .swatches {
    display: inline-flex;
  }
  .swatch {
    width: 10px;
    height: 10px;
  }
  .swatch:first-child {
    border-radius: 2px 0 0 2px;
  }
  .swatch:last-child {
    border-radius: 0 2px 2px 0;
  }
  strong {
    color: var(--qa-text);
  }
  .better { color: var(--qa-text-success); }
  .worse { color: var(--qa-text-danger); }
`;

const row_line = 'color-mix(in srgb, var(--qa-border) 50%, transparent)';
const edge_shadow = '6px 0 6px -4px rgba(0, 0, 0, 0.2)';

export const Table = styled(HTMLTable)`
  && {
    font-variant-numeric: tabular-nums;
  }
  && td {
    text-align: right;
    white-space: nowrap;
  }
  && td ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  && .same, && td.tolerated {
    color: var(--qa-text-muted);
  }
  && .empty {
    color: var(--qa-text-muted);
    opacity: 0.7;
  }

  /* the header: stays under the page's headers (TableScroller moves its .stick rows by --qa-stick) */
  && thead th {
    background: var(--qa-table-surface);
    vertical-align: bottom;
    text-align: right;
    white-space: nowrap;
  }
  && thead th[scope="colgroup"] {
    text-align: center;
  }
  && thead th:first-child {
    text-align: left;
  }
  && thead tr.stick > th {
    position: relative;
    z-index: 3;
    transform: translateY(var(--qa-stick, 0px));
  }
  && thead tr.stick-last > th {
    box-shadow: inset 0 -1px 0 ${row_line};
  }
  && thead[data-stuck] tr.stick-last > th {
    box-shadow: inset 0 -1px 0 var(--qa-border), 0 4px 4px -3px rgba(0, 0, 0, 0.2);
  }
  && thead th.sorted {
    background: color-mix(in srgb, var(--qa-intent-primary) 9%, var(--qa-table-surface));
  }
  && col.sorted {
    background: color-mix(in srgb, var(--qa-intent-primary) 4%, transparent);
  }

  /* metric headers: the label, then which way is better and the target or unit */
  && .metric-label {
    display: block;
  }
  && .metric-details {
    display: block;
    font-size: 11px;
    line-height: 14px;
    font-weight: 400;
    color: var(--qa-text-muted);
  }
  && .sort-button {
    all: unset;
    display: inline-block;
    cursor: pointer;
    border-radius: 2px;
  }
  && .sort-button:focus-visible {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: 2px;
  }
  && .sort-button:hover .metric-label,
  && .sort-button:hover .run-label {
    color: var(--qa-intent-primary);
  }
  && .sort-button .metric-label::after,
  && .sort-button .run-label::after {
    display: inline-block;
    width: 12px;
    font-size: 9px;
    text-align: right;
    vertical-align: 1px;
    content: "";
  }
  && .sort-button[data-sort="ascending"] .metric-label::after,
  && .sort-button[data-sort="ascending"] .run-label::after {
    content: "▲";
    color: var(--qa-intent-primary);
  }
  && .sort-button[data-sort="descending"] .metric-label::after,
  && .sort-button[data-sort="descending"] .run-label::after {
    content: "▼";
    color: var(--qa-intent-primary);
  }
  && th.sorted .metric-label {
    color: var(--qa-intent-primary);
  }

  /* the columns' summaries */
  && tr.summary-row > * {
    vertical-align: top;
    font-size: 11px;
    line-height: 15px;
    font-weight: 400;
    color: var(--qa-text-muted);
    padding-top: 6px;
    padding-bottom: 6px;
    box-shadow: inset 0 -1px 0 var(--qa-border);
  }
  && tr.summary-row > th {
    position: relative;
    z-index: 2;
    background: var(--qa-table-surface);
  }
  && tr.summary-row .number {
    color: var(--qa-text);
  }
  && .histogram {
    display: block;
    margin: 0 0 2px auto;
  }
  && .met.all {
    color: var(--qa-text-success);
  }
  && .met-bar {
    display: inline-block;
    width: 24px;
    height: 4px;
    margin-right: 4px;
    vertical-align: middle;
    border-radius: 2px;
    overflow: hidden;
    background: ${Colors.RED4};
  }
  && .met-bar > span {
    display: block;
    height: 100%;
    background: ${Colors.GREEN4};
  }
  && .changes-bar {
    display: flex;
    gap: 1px;
    width: 64px;
    height: 5px;
    margin: 3px 0 4px auto;
    border-radius: 2px;
    overflow: hidden;
  }
  && .segment-better { background: ${Colors.GREEN4}; }
  && .segment-worse { background: ${Colors.RED4}; }
  && .segment-changed { background: ${Colors.BLUE4}; }
  && .segment-same { background: var(--qa-border); }
  && .summary .better { color: var(--qa-text-success); }
  && .summary .worse { color: var(--qa-text-danger); }

  /* the runs: their names stay on the left when the table scrolls sideways */
  && tbody th {
    position: sticky;
    left: 0;
    z-index: 1;
    max-width: min(420px, 40vw, max(50cqi, 300px));
    background: var(--qa-table-surface);
    text-align: left;
    /* one line per run, as dense as before: long names and tags end with "…", hovering the name tells everything */
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* long names lose their start, their folders: their end tells runs apart. Then the tags, if there is room */
  && .run-header {
    display: flex;
    gap: 5px;
  }
  && .run-header > .run-name-target {
    flex: 0 0 auto;
    max-width: 100%;
  }
  /* what failed always says it */
  && tr[data-failed] .run-name-target {
    max-width: calc(100% - 56px);
  }
  /* the end of long names stays out of the row's button. As max-width: the column keeps its width */
  &&[data-opens-runs] tr:hover .run-name-target,
  &&[data-opens-runs] tr[aria-current] .run-name-target {
    max-width: calc(100% - 28px);
  }
  && .run-name-keep-end {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    direction: rtl;
    text-align: left;
  }
  && .run-tags {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* narrow boxes, e.g. next to the run pane: room for the metrics, as people came for them */
  @container (max-width: 640px) {
    && td, && th {
      padding-left: 7px;
      padding-right: 7px;
    }
    && tbody th {
      max-width: max(35cqi, 160px);
    }
  }
  && thead tr > th:first-child {
    position: sticky;
    left: 0;
    z-index: 4;
  }
  && tr.summary-row > th:first-child {
    z-index: 2;
  }
  && tbody tr > * {
    box-shadow: inset 0 -1px 0 ${row_line};
  }
  && tbody tr:hover > * {
    background-image: linear-gradient(var(--qa-hover), var(--qa-hover));
  }
  /* failed runs: muted, with a red mark. &&&: over the line Blueprint draws on the first row in dark mode */
  && tbody tr[data-failed] > td {
    opacity: 0.55;
  }
  &&& tbody tr[data-failed] > th {
    box-shadow: inset 3px 0 0 var(--qa-text-danger), inset 0 -1px 0 ${row_line};
  }
  /* a shadow on the right of the first column, when columns scroll under it */
  [data-scrolled] && tr > th:first-child {
    box-shadow: inset 0 -1px 0 ${row_line}, ${edge_shadow};
  }
  [data-scrolled] &&& tbody tr[data-failed] > th {
    box-shadow: inset 3px 0 0 var(--qa-text-danger), inset 0 -1px 0 ${row_line}, ${edge_shadow};
  }
  /* Blueprint's tags are positioned: browsers would draw them under the "…" that replaces those that don't fit */
  && th[scope="row"] .bp6-tag {
    position: static;
  }
  && .run-label {
    display: inline-block;
  }

  /* rows that open their run in the run pane (openRuns.jsx): the open one is framed, so that its cells keep their colors */
  &&[data-opens-runs] tbody tr[data-run] {
    cursor: pointer;
  }
  && .open-run {
    all: unset;
    position: absolute;
    /* inside of the open run's frame */
    top: 2px;
    right: 0;
    bottom: 2px;
    display: flex;
    align-items: center;
    padding: 0 8px 0 20px;
    color: var(--qa-text-muted);
    /* like the row under the pointer, over the end of long names */
    background: linear-gradient(var(--qa-hover), var(--qa-hover)), var(--qa-table-surface);
    mask-image: linear-gradient(to right, transparent, #000 16px);
    cursor: pointer;
    opacity: 0;
  }
  && tr:hover .open-run,
  && .open-run:focus-visible,
  && tr[aria-current] .open-run {
    opacity: 1;
  }
  && .open-run:hover,
  && .open-run:focus-visible,
  && tr[aria-current] .open-run {
    color: var(--qa-intent-primary);
  }
  && .open-run:focus-visible svg {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: 2px;
    border-radius: 2px;
  }
  &&& tbody tr[aria-current] > * {
    box-shadow: inset 0 2px 0 var(--qa-intent-primary), inset 0 -2px 0 var(--qa-intent-primary);
  }
  &&& tbody tr[aria-current] > th {
    background-image: linear-gradient(var(--qa-hover), var(--qa-hover));
    box-shadow: inset 3px 0 0 var(--qa-intent-primary), inset 0 2px 0 var(--qa-intent-primary), inset 0 -2px 0 var(--qa-intent-primary);
  }
  [data-scrolled] &&& tbody tr[aria-current] > th {
    box-shadow: inset 3px 0 0 var(--qa-intent-primary), inset 0 2px 0 var(--qa-intent-primary), inset 0 -2px 0 var(--qa-intent-primary), ${edge_shadow};
  }

  /* several results per metric (the Metrics table with 2 references or more): a column per result, in its color.
     The base's column is tinted, the other cells say their change under their value, the best value is bold. */
  && .side-header {
    font-weight: 600;
  }
  && .side-header .dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 5px;
    border-radius: 50%;
    background: var(--side-color);
  }
  && .side-first {
    border-left: 1px solid var(--qa-border);
  }
  && thead th.side-base {
    background: color-mix(in srgb, var(--side-color) 12%, var(--qa-table-surface));
  }
  && td.side-base {
    background: color-mix(in srgb, var(--side-color) 9%, transparent);
  }
  && td.side-cell {
    vertical-align: top;
    font-variant-numeric: tabular-nums;
  }
  && td.side-cell.best .value {
    font-weight: 700;
  }
  && td.side-cell .delta {
    display: block;
    font-size: 11px;
    line-height: 13px;
    color: var(--qa-text-muted);
  }
  && td.side-cell .delta.better { color: var(--qa-text-success); }
  && td.side-cell .delta.worse { color: var(--qa-text-danger); }
`;
