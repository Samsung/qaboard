// A table people work with: sorted by a click on a column, filtered, its columns chosen, copied to a spreadsheet, walked
// with the keyboard. Thousands of rows: only those in view are in the page.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Checkbox, Icon, PopoverNext } from "@blueprintjs/core";

import { asTSV, rowFilter, sortRows } from "./table";
import { useMemory } from "./nav";
import { plural, text } from "./format";
import { Button, Copy, Empty, Search } from "./ui";

const ROW = 30;       // pixels, styles.css
const WINDOWED = 120; // rows: fewer are all in the page
const AROUND = 12;    // rows drawn above and below what's in view

// columns: [{ key, name, value: row => ..., render?: row => ..., sort?: row => ..., numeric?, title?, hidden? (until people show it),
//   highFirst? (the first click sorts from the highest) }]. The first one names the rows: it stays when the others scroll
// rowKey(row): a string or a number. onOpen(row, rows as they are shown): a click. opened: the row's key
// sort, filter: what it starts with. search={false}: without the text to filter by. unit: what rows are, "run". bar: what comes with the filter. id: what we remember its state by
export function DataTable({ id, columns, rows, rowKey, onOpen, opened, unit = "row", units, sort: first_sort, filter: first_filter = "", bar, search = true, empty, plain = false, height }) {
  const [query, setQuery] = useMemory(`${id} filter`, first_filter);
  const [sort, setSort] = useMemory(`${id} sort`, first_sort ?? null);
  const [toggled, setToggled] = useMemory(`${id} columns`, {});
  const shown_columns = useMemo(() => columns.filter((column, i) => i === 0 || !(toggled[column.key] ?? column.hidden)), [columns, toggled]);
  const shown = useMemo(() => {
    const kept = query.trim() ? rows.filter(rowFilter(query, columns)) : rows;
    return sortRows(kept, columns.find(c => c.key === sort?.key), sort?.descending);
  }, [rows, columns, query, sort]);

  const scroller = useRef(null), head = useRef(null);
  const [view, setView] = useState({ top: 0, height: 600 });
  const windowed = shown.length > WINDOWED;
  const from = windowed ? Math.max(0, Math.min(shown.length - 1, Math.floor(view.top / ROW) - AROUND)) : 0;
  const to = windowed ? Math.min(shown.length, Math.ceil((view.top + view.height) / ROW) + AROUND) : shown.length;
  const look = () => {
    const { scrollTop: top, clientHeight } = scroller.current;
    // a few rows at a time: scrolling doesn't draw at each pixel
    setView(last => Math.abs(last.top - top) < ROW * 4 && last.height === clientHeight ? last : { top, height: clientHeight });
  };
  // Columns only get wider: they don't dance as rows come and go
  useLayoutEffect(() => {
    for (const th of windowed ? head.current?.children ?? [] : []) th.style.minWidth = `${Math.max(parseFloat(th.style.minWidth) || 0, th.offsetWidth)}px`;
  });

  const sortBy = column => {
    const descending = sort?.key === column.key ? !sort.descending : !!column.highFirst;
    setSort({ key: column.key, descending });
    scroller.current.scrollTop = 0;
  };
  const keys = event => {
    const row = event.target.closest("tr[data-row]");
    if (!row || event.target !== row) return;
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); row.click(); return; }
    const next = { ArrowDown: row.nextElementSibling, j: row.nextElementSibling, ArrowUp: row.previousElementSibling, k: row.previousElementSibling }[event.key];
    if (next?.matches("tr[data-row]")) { event.preventDefault(); next.focus(); }
  };
  const names = units ?? `${unit}s`;
  return <div className="qa-datatable">
    {!plain && <div className="qa-row qa-table-bar">
      {search && <Search value={query} onChange={setQuery} placeholder={`Filter ${names}`} title={`Words, -word to exclude, conditions like ${text(columns.find(c => c.numeric)?.name ?? "metric").toLowerCase()}>30`}/>}
      {bar}
      <span className="qa-muted qa-small" role="status">{shown.length === rows.length ? plural(rows.length, unit, names) : `${shown.length.toLocaleString("en")} of ${plural(rows.length, unit, names)}`}</span>
      <span className="qa-grow"/>
      {columns.length > 3 && <PopoverNext placement="bottom-end" content={<div className="qa-menu">{columns.slice(1).map(column =>
        <Checkbox key={column.key} checked={!(toggled[column.key] ?? column.hidden)} label={text(column.name)} onChange={event => { const hidden = !event.currentTarget.checked; setToggled(all => ({ ...all, [column.key]: hidden })); }}/>)}</div>}>
        <Button className="qa-quiet" title="Choose the columns" aria-label="Choose the columns"><Icon icon="column-layout" size={12}/></Button>
      </PopoverNext>}
      <Copy what="Copy the table, for a spreadsheet" value={() => asTSV(shown_columns, shown)}/>
    </div>}
    {rows.length === 0 ? <Empty>{empty ?? `No ${names}`}</Empty> : <div className="qa-scroll qa-grid" ref={scroller} onScroll={windowed ? look : undefined} style={{ maxHeight: height }}>
      {/* the keys move between its rows, that have the focus */}
      {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
      <table onKeyDown={onOpen ? keys : undefined} aria-rowcount={shown.length}>
        <thead><tr ref={head}>{shown_columns.map(column => {
          const sorted = sort?.key === column.key;
          return <th key={column.key} className={column.numeric ? "qa-num" : undefined} title={column.title} aria-sort={sorted ? (sort.descending ? "descending" : "ascending") : undefined}>
            <button type="button" onClick={() => sortBy(column)}>{column.head ?? text(column.name)}<span className="qa-sorted" aria-hidden="true">{sorted ? (sort.descending ? "▼" : "▲") : ""}</span></button>
          </th>;
        })}</tr></thead>
        <tbody>
          {from > 0 && <tr aria-hidden="true" style={{ height: from * ROW }}/>}
          {shown.slice(from, to).map(row => {
            const key = rowKey(row);
            return <tr key={key} data-row className={onOpen ? "qa-clickable" : undefined} aria-selected={opened !== undefined && opened === key ? true : undefined}
              tabIndex={onOpen ? 0 : undefined} onClick={onOpen ? () => onOpen(row, shown) : undefined}>
              {shown_columns.map((column, i) => <td key={column.key} className={`${column.numeric ? "qa-num" : ""}${i === 0 ? " qa-name" : ""}`}>{column.render ? column.render(row) : text(column.value(row))}</td>)}
            </tr>;
          })}
          {to < shown.length && <tr aria-hidden="true" style={{ height: (shown.length - to) * ROW }}/>}
        </tbody>
      </table>
      {shown.length === 0 && <Empty>No {unit} matches “{query}”. <Button onClick={() => setQuery("")}>Show all</Button></Empty>}
    </div>}
  </div>;
}

export default DataTable;
