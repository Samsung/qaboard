// Tables people sort by clicking their headers: the header (a button, with aria-sort), the next sort when one is
// clicked, and the rows sorted in the browser for tables that have all their rows (server-paged ones send `sort`).
// A sort is {key, desc}. Empty values (null, undefined, '') go last, whichever the direction.
import { useState } from "react";
import { Classes, Icon } from "@blueprintjs/core";
import styled from "styled-components";


const Button = styled.button`
  all: unset;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  &:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: 2px; }
`;

// `numeric`: right-aligned, and descending first (the biggest, the latest), like `first: 'desc'`
export const SortHeader = ({ column, sort, onSort, numeric, first, title, style, children }) => {
  const active = sort?.key === column;
  return <th aria-sort={active ? (sort.desc ? 'descending' : 'ascending') : 'none'} title={title} style={{ whiteSpace: 'nowrap', ...(numeric ? { textAlign: 'right' } : {}), ...style }}>
    <Button type="button" onClick={() => onSort(column, first ?? (numeric ? 'desc' : 'asc'))}>
      {children}
      <Icon icon={active ? (sort.desc ? 'caret-down' : 'caret-up') : 'double-caret-vertical'} size={12} className={active ? undefined : Classes.TEXT_MUTED} style={{ opacity: active ? 1 : 0.4 }}/>
    </Button>
  </th>;
};

// Clicking the sorted column turns it around; another column sorts by it, in its first direction
export const nextSort = (sort, key, first = 'asc') => sort?.key === key ? { key, desc: !sort.desc } : { key, desc: first === 'desc' };

// ?sort= of APIs: "created_date", or "-created_date" descending
export const sortParam = sort => sort ? `${sort.desc ? '-' : ''}${sort.key}` : undefined;
export const readSortParam = value => value ? { key: value.replace(/^-/, ''), desc: value.startsWith('-') } : null;

const empty = value => value === null || value === undefined || value === '' || (typeof value === 'number' && Number.isNaN(value));
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

export const compareValues = (a, b) => {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  if (typeof a === 'boolean' && typeof b === 'boolean') return Number(a) - Number(b);
  return collator.compare(String(a), String(b));
};

// `valueOf(row, key)`: what a column sorts by (default: row[key]). Stable: ties keep their order.
export const sortRows = (rows, sort, valueOf = (row, key) => row[key]) => {
  if (!sort || !rows) return rows;
  return rows
    .map((row, index) => ({ row, index, value: valueOf(row, sort.key) }))
    .sort((x, y) => {
      const ex = empty(x.value), ey = empty(y.value);
      if (ex || ey) return ex === ey ? x.index - y.index : ex ? 1 : -1;
      const order = compareValues(x.value, y.value);
      return (sort.desc ? -order : order) || x.index - y.index;
    })
    .map(({ row }) => row);
};

// A table's sort, in the component: [sort, onSort] for SortHeader. `initial`: null keeps the server's order
export const useSort = (initial = null) => {
  const [sort, setSort] = useState(initial);
  return [sort, (key, first) => setSort(current => nextSort(current, key, first))];
};
