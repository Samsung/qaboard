// A table saved as a file, next to the reference's: what changed cell by cell, or its columns as curves
import { useEffect, useMemo, useState } from "react";

import { cell_text, column_index, read_table } from "../viewers/csv/parse";
import { ADDED, CHANGED, REMOVED, SAME, cell_changed, compare_tables, key_columns } from "../viewers/csv/compare";
import { axis_choices, axis_column, curve_columns, opens_on, plan_plots, thin } from "../viewers/csv/curves";
import { number, plural } from "./format";
import { DataTable } from "./DataTable";
import { LineChart, WhenNear } from "./charts";
import { Choice, Loading, Notes, Select } from "./ui";

const NAMES = { [SAME]: "same", [CHANGED]: "changed", [ADDED]: "new", [REMOVED]: "gone" };

// Files read a slice at a time: { table, reference?, comparison?, notes } or { error }
function useTables(text, ref_text, path, partial) {
  const [state, setState] = useState({});
  useEffect(() => {
    const aborted = new AbortController();
    const { signal } = aborted;
    (async () => {
      try {
        const table = await read_table(text, { path, partial, signal });
        let reference, comparison;
        const notes = table.uneven ? [`${plural(table.uneven, "line")} with another number of columns`] : [];
        if (typeof ref_text === "string") {
          try {
            reference = await read_table(ref_text, { path, partial, signal });
            comparison = await compare_tables(table, reference, { keys: key_columns(table, reference), signal });
          } catch (error) {
            if (signal.aborted) return;
            notes.push(`The reference's isn't a table: ${error.message}`);
          }
        }
        if (!signal.aborted) setState({ of: text, table, reference, comparison, notes });
      } catch (error) {
        if (!signal.aborted) setState({ of: text, error });
      }
    })();
    return () => aborted.abort();
  }, [text, ref_text, path, partial]);
  return state.of === text ? state : {};
}

function Curves({ table, reference, labels }) {
  const [x, setX] = useState(undefined);
  const charts = useMemo(() => {
    const tables = [table, reference].filter(Boolean);
    const names = curve_columns(table, x);
    // a chart per column when there is a reference: which line is whose must stay clear
    const plots = reference ? names.map(name => ({ names: [name], ...plan_plots(tables, [name])[0] })) : plan_plots(tables, names);
    const values_of = (t, name) => {
      const axis = axis_column(t, x), column = t.columns[column_index(t, name)];
      if (column?.kind !== "number") return null;
      return thin(axis >= 0 ? t.columns[axis].values : Array.from({ length: t.length }, (_, r) => r + 1), column.values);
    };
    return plots.map(plot => ({
      title: plot.names.length === 1 ? plot.names[0] : plot.unit || plot.names.join(", "), log: !!plot.log,
      lines: reference
        ? tables.map((t, i) => ({ values: values_of(t, plot.names[0]), i })).filter(({ values }) => values).map(({ values, i }) => ({ name: i ? labels.reference : labels.new, className: i ? "qa-line-reference" : "qa-line-new", ...values }))
        : plot.names.map((name, i) => ({ name, className: plot.names.length === 1 ? "qa-line-new" : `qa-line-${i + 1}`, ...values_of(table, name) })),
    }));
  }, [table, reference, x, labels.new, labels.reference]);
  const axis = axis_column(table, x);
  return <>
    <div className="qa-row qa-table-bar"><Select label="By" value={x ?? ""} onChange={setX}><option value="">{axis >= 0 && !x ? table.columns[axis].name : "automatic"}</option>{axis_choices(table).map(name => <option key={name} value={name}>{name}</option>)}</Select></div>
    <div className="qa-charts">{charts.map((chart, i) => <WhenNear key={i}><LineChart {...chart} x_title={axis >= 0 ? table.columns[axis].name : "row"}/></WhenNear>)}</div>
  </>;
}

export function CsvViewer({ text, ref_text, labels, path, truncated, fallback }) {
  const { table, reference, comparison, notes, error } = useTables(text, ref_text, path, truncated);
  const [chosen, setView] = useState(null);
  const [kept, setKept] = useState(null);
  const columns = useMemo(() => table && [
    ...table.columns.map((column, c) => {
      const value_of = i => { const r = comparison ? comparison.rows[i] : i; return r < 0 ? undefined : column.kind === "number" ? column.values[r] : column.values[r]; };
      const was = i => { const ref_c = comparison.ref_columns[c]; return ref_c < 0 ? null : cell_text(reference, comparison.ref_rows[i], ref_c); };
      return {
        key: `${c}`, name: column.name, numeric: column.kind === "number", value: value_of,
        render: i => {
          if (!comparison) return cell_text(table, i, c);
          const [r, status] = [comparison.rows[i], comparison.status[i]];
          if (status === REMOVED) return <span className="qa-gone">{was(i)}</span>;
          const now = cell_text(table, r, c);
          if (status !== CHANGED || !cell_changed(comparison, r, comparison.ref_rows[i], c)) return now;
          const before = reference.columns[comparison.ref_columns[c]]?.values[comparison.ref_rows[i]];
          const change = typeof before === "number" && typeof column.values[r] === "number" ? column.values[r] - before : null;
          return <span className="qa-other" title={change !== null && Number.isFinite(change) ? `${change > 0 ? "+" : ""}${number(change)}` : undefined}><s>{was(i)}</s> {now}</span>;
        },
      };
    }),
    ...(comparison ? [{ key: "status", name: "vs reference", value: i => NAMES[comparison.status[i]], render: i => comparison.status[i] === SAME ? <span className="qa-muted">same</span> : <span className="qa-badge">{NAMES[comparison.status[i]]}</span> }] : []),
  ], [table, reference, comparison]);
  const counts = comparison?.counts;
  const differ = counts ? counts[CHANGED] + counts[ADDED] + counts[REMOVED] : 0;
  const which = kept ?? (differ ? "changed" : "all");
  const rows = useMemo(() => {
    if (!table) return [];
    const all = Array.from({ length: comparison ? comparison.length : table.length }, (_, i) => i);
    return comparison && which === "changed" ? all.filter(i => comparison.status[i] !== SAME) : all;
  }, [table, comparison, which]);
  if (error) return fallback(error.message);
  if (!table) return <Loading what="the table"/>;
  const can_plot = table.length > 1 && curve_columns(table).length > 0;
  const view = can_plot ? chosen ?? opens_on(table) : "table";
  return <div className="qa-csv">
    <div className="qa-row qa-table-bar">
      {can_plot && <Choice label="How the table is shown" value={view} onChange={setView} options={[["table", "Table"], ["curves", "Curves"]]}/>}
      {counts && <span>{differ === 0 ? <span className="qa-badge">Identical to {labels.reference}</span> : <span className="qa-muted">{counts[CHANGED]} changed, {counts[ADDED]} new, {counts[REMOVED]} gone, {counts[SAME]} same rows{comparison.keys.length > 0 && <> (matched by {comparison.keys.join(", ")})</>}</span>}</span>}
      {counts && differ > 0 && view === "table" && <Choice label="Rows shown" value={which} onChange={setKept} options={[["changed", "What changed"], ["all", "All rows"]]}/>}
    </div>
    <Notes notes={[...(notes ?? []), ...(truncated ? ["Only the start of the file: it's large."] : [])]}/>
    {view === "curves" ? <Curves table={table} reference={reference} labels={labels}/> : <DataTable id={`csv ${path}`} columns={columns} rows={rows} rowKey={i => i}/>}
  </div>;
}

export default CsvViewer;
