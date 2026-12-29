// A table in AG Grid (Community, MIT): sorted, filtered and resized by its columns, whatever its size, since only the cells
// in view are drawn. Compared, its rows come with those of the reference: what a cell was is next to what it is now.
//
// A standalone component, given tables (parse.js) and their comparison (compare.js): it imports nothing from the app
// (a test checks it). Its colors are the theme's CSS variables. AG Grid loads nothing from elsewhere: no fonts, no telemetry.
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import {
  CellStyleModule, ClientSideRowModelModule, ColumnAutoSizeModule, ExternalFilterModule, NumberFilterModule, QuickFilterModule,
  RowStyleModule, TextFilterModule, themeQuartz,
} from "ag-grid-community";

import { cell_text, column_index } from "./parse";
import { ADDED, CHANGED, REMOVED, SAME, STATUS_NAMES, cell_changed } from "./compare";
import "./csv.css";

const MODULES = [
  CellStyleModule, ClientSideRowModelModule, ColumnAutoSizeModule, ExternalFilterModule, NumberFilterModule, QuickFilterModule,
  RowStyleModule, TextFilterModule,
];

const ROW_HEIGHT = 26;
const HEADER_HEIGHT = 30;
const theme = themeQuartz.withParams({
  browserColorScheme: 'inherit',
  backgroundColor: 'var(--qa-surface)',
  foregroundColor: 'var(--qa-text)',
  headerBackgroundColor: 'var(--qa-surface-alt)',
  borderColor: 'var(--qa-border)',
  accentColor: 'var(--qa-intent-primary)',
  fontFamily: 'inherit',
  fontSize: 12,
  spacing: 4,
  cellHorizontalPadding: 8,
  rowHeight: ROW_HEIGHT,
  headerHeight: HEADER_HEIGHT,
  wrapperBorderRadius: 2,
  // a table of two rows isn't given the room of six
  autoHeightMinBodyHeight: ROW_HEIGHT,
});

// Up to this many rows, the table is as high as its rows
const SHORT = 14;
const MAX_COLUMN_WIDTH = 360;

const SYMBOLS = { [SAME]: '', [CHANGED]: '~', [ADDED]: '+', [REMOVED]: '−' };

const short_number = value => Number.isInteger(value) && Math.abs(value) < 1e15 ? String(value)
  : Math.abs(value) >= 1e6 || Math.abs(value) < 1e-4 ? value.toExponential(2) : String(+value.toPrecision(4));
const signed = value => `${value > 0 ? '+' : '−'}${short_number(Math.abs(value))}`;
// "+0.01 (+0.17%)"
const change_text = (value, was) => {
  if (!Number.isFinite(value) || !Number.isFinite(was)) return '';
  const change = value - was;
  return was !== 0 ? `${signed(change)} (${signed(change / Math.abs(was) * 100)}%)` : signed(change);
};

// The row and the table a cell is from: removed rows are the reference's
const source = (table, comparison, i, c) => {
  if (!comparison) return [table, i, c];
  const r = comparison.rows[i];
  return r >= 0 ? [table, r, c] : [comparison.ref, comparison.ref_rows[i], comparison.ref_columns[c]];
};
const text_of = (table, comparison, i, c) => {
  const [from, r, column] = source(table, comparison, i, c);
  return column >= 0 ? cell_text(from, r, column) : '';
};
// what sorts and filters use
const value_of = (table, comparison, i, c) => {
  const [from, r, column] = source(table, comparison, i, c);
  if (column < 0) return null;
  const { kind, values } = from.columns[column];
  if (kind !== 'number') return table.columns[c].kind === 'number' ? null : values[r];
  if (table.columns[c].kind !== 'number') return cell_text(from, r, column);
  return values[r] === values[r] ? values[r] : null;
};

const ComparedCell = ({ data, comparison, c, name }) => {
  const { table, ref, rows, ref_rows, ref_columns } = comparison;
  const text = text_of(table, comparison, data.i, c);
  const r = rows[data.i], ref_r = ref_rows[data.i];
  if (r < 0 || ref_r < 0 || !cell_changed(comparison, r, ref_r, c)) return text;
  const was = cell_text(ref, ref_r, ref_columns[c]);
  const change = table.columns[c].kind === 'number' && ref.columns[ref_columns[c]].kind === 'number'
    ? change_text(table.columns[c].values[r], ref.columns[ref_columns[c]].values[ref_r]) : '';
  return <span className="qa-csv-changed" title={`${was || 'empty'} in ${name}${change ? `: ${change}` : ''}`}>
    {text || <i>empty</i>} <span className="qa-csv-was">← {was || <i>empty</i>}</span>
  </span>;
};

const StatusCell = ({ data, comparison }) => {
  const status = comparison.status[data.i];
  return status === SAME ? null : <span role="img" aria-label={STATUS_NAMES[status]} title={STATUS_NAMES[status]}>{SYMBOLS[status]}</span>;
};

const ROW_CLASSES = { [ADDED]: 'qa-csv-added', [REMOVED]: 'qa-csv-removed' };

// table: read_table's. comparison: compare_tables', without it the table is shown alone.
// columns: the names of those shown, all by default. only_differences: hides the rows that are the same.
// filter: a text rows must have. names: { reference }, what the reference is called. height: when rows don't all fit.
export const CsvTable = ({ table, comparison, columns, only_differences = false, filter = '', names = { reference: 'the reference' }, height = 420, label = 'Table' }) => {
  const length = comparison?.length ?? table.length;
  const row_data = useMemo(() => Array.from({ length }, (_, i) => ({ i })), [length]);
  const [api, setApi] = useState(null);
  const column_defs = useMemo(() => {
    const shown = columns?.length > 0 ? [...new Set(columns.map(name => column_index(table, name)))].filter(c => c >= 0) : table.columns.map((_, c) => c);
    return [
      ...(comparison ? [{
        colId: 'status', headerName: '', pinned: 'left', width: 34, minWidth: 34, maxWidth: 34, resizable: false, sortable: false, filter: false, suppressMovable: true,
        cellClass: 'qa-csv-status', cellRenderer: StatusCell, cellRendererParams: { comparison }, headerTooltip: 'What changed',
        getQuickFilterText: () => '',
      }] : []),
      ...shown.map((c, position) => {
        const { name, kind, unit } = table.columns[c];
        return {
          colId: String(c),
          // which row it is stays in view in a wide table
          ...(position === 0 && comparison?.is_key[c] ? { pinned: 'left' } : {}),
          headerName: unit && !name.includes(unit) ? `${name} (${unit})` : name,
          valueGetter: ({ data }) => value_of(table, comparison, data.i, c),
          valueFormatter: ({ data }) => text_of(table, comparison, data.i, c),
          getQuickFilterText: ({ data }) => text_of(table, comparison, data.i, c),
          filter: kind === 'number' ? 'agNumberColumnFilter' : 'agTextColumnFilter',
          ...(kind === 'number' ? { type: 'rightAligned', cellClass: ['ag-right-aligned-cell', 'qa-csv-number'] } : {}),
          ...(comparison ? {
            cellRenderer: ComparedCell, cellRendererParams: { comparison, c, name: names.reference },
            cellClassRules: { 'qa-csv-changed-cell': ({ data }) => comparison.status[data.i] === CHANGED && cell_changed(comparison, comparison.rows[data.i], comparison.ref_rows[data.i], c) },
          } : {}),
        };
      }),
    ];
  }, [table, comparison, columns, names.reference]);

  const nb_shown = only_differences && comparison ? length - comparison.counts[SAME] : length;
  const is_short = nb_shown <= SHORT;
  const has_filter = useCallback(() => only_differences && !!comparison, [only_differences, comparison]);
  const status = comparison?.status;
  const passes = useCallback(({ data }) => status?.[data.i] !== SAME, [status]);
  // the grid only asks again which rows pass when it's told to
  useEffect(() => {
    if (api && !api.isDestroyed()) api.onFilterChanged();
  }, [api, has_filter, passes]);

  return <div className="qa-csv-table" style={is_short ? undefined : { height }} role="region" aria-label={label}>
    <AgGridReact
      modules={MODULES}
      theme={theme}
      rowData={row_data}
      columnDefs={column_defs}
      defaultColDef={DEFAULT_COLUMN}
      // in the table, a short one would cut its columns' menus
      popupParent={document.body}
      postProcessPopup={over_drawers}
      domLayout={is_short ? 'autoHeight' : 'normal'}
      autoSizeStrategy={AUTO_SIZE}
      onGridReady={event => setApi(event.api)}
      rowClassRules={comparison ? ROW_RULES(comparison) : undefined}
      isExternalFilterPresent={has_filter}
      doesExternalFilterPass={passes}
      quickFilterText={filter}
      cacheQuickFilter
      enableCellTextSelection
      ensureDomOrder
      suppressDragLeaveHidesColumns
      suppressColumnVirtualisation={table.columns.length <= 30}
      animateRows={false}
      overlayNoRowsTemplate="<span>No rows</span>"
    />
  </div>;
};
// menus are in the page: over the panes and drawers that can have the table (z-index 21)
const over_drawers = ({ ePopup }) => { ePopup.style.zIndex = '25'; };
const DEFAULT_COLUMN = { sortable: true, resizable: true, minWidth: 50 };
const AUTO_SIZE = { type: 'fitCellContents', defaultMaxWidth: MAX_COLUMN_WIDTH };
const ROW_RULES = comparison => Object.fromEntries(Object.entries(ROW_CLASSES).map(([status, name]) => [name, ({ data }) => comparison.status[data.i] === Number(status)]));

export default CsvTable;
