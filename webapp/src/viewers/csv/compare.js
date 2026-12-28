// Two tables compared: rows matched by a key, so that a value that moves isn't a row lost and another added. Pure JS.
import { cell_text, column_index } from "./parse";
import { axis_column } from "./curves";

export const SAME = 0, CHANGED = 1, ADDED = 2, REMOVED = 3;
export const STATUS_NAMES = ['same', 'changed', 'added', 'removed'];

// What a row is called: a number by its value (1.0 and 1 are the same), a text without the spaces around it
const key_part = (table, r, c) => {
  const { kind, values } = table.columns[c];
  return kind === 'number' && Number.isFinite(values[r]) ? String(values[r]) : cell_text(table, r, c).trim();
};
const key_of = (table, r, columns) => columns.length === 1 ? key_part(table, r, columns[0]) : columns.map(c => key_part(table, r, c)).join('\0');

const is_unique = (table, columns) => {
  const seen = new Set();
  for (let r = 0; r < table.length; r++) {
    const key = key_of(table, r, columns);
    if (key === '' || seen.has(key)) return false;
    seen.add(key);
  }
  return true;
};
const have_common_keys = (table, ref, columns, ref_columns) => {
  const keys = new Set();
  for (let r = 0; r < ref.length; r++) keys.add(key_of(ref, r, ref_columns));
  for (let r = 0; r < table.length; r++) if (keys.has(key_of(table, r, columns))) return true;
  return false;
};

const KEY_NAME = /^#?\s*(id|name|key|label|\w+[ _]?(id|name|key))$/i;

// The names of the columns that say which row is which, [] when rows are matched by their position. wanted: from
// qaboard.yaml or people, a name or several. Else a column named id, name..., what the table was logged along, or the
// first column of texts: with a value per row, some of them in both tables.
export const key_columns = (table, ref, wanted) => {
  if (wanted !== undefined && wanted !== null) {
    const asked = [].concat(wanted).map(name => column_index(table, name)).filter(c => c >= 0 && column_index(ref, table.columns[c].name) >= 0);
    if (asked.length > 0 || (Array.isArray(wanted) && wanted.length === 0)) return asked.map(c => table.columns[c].name);
  }
  const candidates = [
    ...table.columns.map((column, c) => KEY_NAME.test(column.name) ? c : -1),
    axis_column(table),
    ...table.columns.map((column, c) => column.kind !== 'number' ? c : -1),
  ].filter(c => c >= 0);
  for (const c of new Set(candidates)) {
    const ref_c = column_index(ref, table.columns[c].name);
    if (ref_c >= 0 && is_unique(table, [c]) && is_unique(ref, [ref_c]) && have_common_keys(table, ref, [c], [ref_c])) return [table.columns[c].name];
  }
  return [];
};


// ==== Tolerance ====
// qaboard.yaml's: 0.05, "2%" (of the reference's value), or one per column: { rt: 0.05, area: "2%" }
const read_tolerance = value => {
  if (typeof value === 'number') return value >= 0 ? { absolute: value } : null;
  const [, number, percent] = /^\s*(\d*\.?\d+(?:e[-+]?\d+)?)\s*(%?)\s*$/i.exec(String(value ?? '')) ?? [];
  if (number === undefined) return null;
  return percent ? { relative: Number(number) / 100 } : { absolute: Number(number) };
};
// => by column index of the table
export const tolerances = (table, tolerance) => {
  const is_map = tolerance !== null && typeof tolerance === 'object' && !Array.isArray(tolerance);
  const by_column = new Map(is_map ? Object.entries(tolerance).map(([name, value]) => [column_index(table, name), read_tolerance(value)]) : []);
  const for_all = is_map ? null : read_tolerance(tolerance);
  return table.columns.map((_, c) => by_column.get(c) ?? for_all);
};

// Whether a number differs from the reference's. Decimal numbers aren't exact: 6.01 to 6.02 is within 0.01
const differs = (value, was, tolerance) => {
  if (value === was) return false;
  if (value !== value || was !== was) return value === value || was === was;
  if (!tolerance) return true;
  const allowed = tolerance.absolute ?? tolerance.relative * Math.abs(was);
  return !(Math.abs(value - was) <= allowed * (1 + 1e-9) + Number.EPSILON * Math.max(Math.abs(value), Math.abs(was)));
};
export const cell_changed = ({ table, ref, ref_columns, allowed, is_key }, r, ref_r, c) => {
  const ref_c = ref_columns[c];
  // a column only one of them has: said once, not on each row
  if (ref_c < 0 || is_key[c]) return false;
  const column = table.columns[c], other = ref.columns[ref_c];
  if (column.kind === 'number' && other.kind === 'number') return differs(column.values[r], other.values[ref_r], allowed[c]);
  return cell_text(table, r, c).trim() !== cell_text(ref, ref_r, ref_c).trim();
};


const SLICE_MS = 25;
const pause = () => new Promise(resolve => { setTimeout(resolve); });

// keys: names of the columns rows are matched by ([]: by their position). Rows with the same key are matched in order.
// => { table, ref, keys, ref_columns: the reference's index of each column, allowed, length,
//      rows: the table's row (-1: removed), ref_rows (-1: added), status, counts: by status,
//      only_new, only_ref: names of the columns that only one has }
// Rows are in the table's order; those removed are after the row they followed in the reference.
export const compare_tables = async (table, ref, { keys, tolerance, signal } = {}) => {
  const columns = keys.map(name => column_index(table, name));
  const ref_key_columns = keys.map(name => column_index(ref, name));
  const ref_columns = table.columns.map(column => column_index(ref, column.name));
  const comparison = { table, ref, keys, ref_columns, allowed: tolerances(table, tolerance), is_key: table.columns.map((_, c) => columns.includes(c)) };

  let since = performance.now();
  const is_long = i => (i & 1023) === 0 && performance.now() - since > SLICE_MS;
  const breathe = async () => {
    await pause();
    signal?.throwIfAborted();
    since = performance.now();
  };

  // the reference's row for each row
  const matched = new Int32Array(table.length).fill(-1);
  const taken = new Int32Array(ref.length).fill(-1);
  if (keys.length === 0) {
    for (let r = 0; r < Math.min(table.length, ref.length); r++) { matched[r] = r; taken[r] = r; }
  } else {
    // the first row with a key, then the next one with the same
    const first = new Map(), last = new Map();
    const next = new Int32Array(ref.length).fill(-1);
    for (let r = 0; r < ref.length; r++) {
      if (is_long(r)) await breathe();
      const key = key_of(ref, r, ref_key_columns);
      if (first.has(key)) next[last.get(key)] = r;
      else first.set(key, r);
      last.set(key, r);
    }
    for (let r = 0; r < table.length; r++) {
      if (is_long(r)) await breathe();
      const key = key_of(table, r, columns);
      const found = first.get(key) ?? -1;
      if (found < 0) continue;
      matched[r] = found;
      taken[found] = r;
      first.set(key, next[found]);
    }
  }

  const removed_after = new Map();
  let nb_removed = 0;
  let previous = -1;
  for (let r = 0; r < ref.length; r++) {
    if (taken[r] >= 0) { previous = taken[r]; continue; }
    if (!removed_after.has(previous)) removed_after.set(previous, []);
    removed_after.get(previous).push(r);
    nb_removed++;
  }

  const length = table.length + nb_removed;
  const rows = new Int32Array(length), ref_rows = new Int32Array(length), status = new Uint8Array(length);
  const counts = [0, 0, 0, 0];
  let i = 0;
  const add = (r, ref_r, state) => {
    rows[i] = r;
    ref_rows[i] = ref_r;
    status[i] = state;
    counts[state]++;
    i++;
  };
  const add_removed = after => removed_after.get(after)?.forEach(r => add(-1, r, REMOVED));
  add_removed(-1);
  for (let r = 0; r < table.length; r++) {
    if (is_long(r)) await breathe();
    const ref_r = matched[r];
    if (ref_r < 0) add(r, -1, ADDED);
    else add(r, ref_r, table.columns.some((_, c) => cell_changed(comparison, r, ref_r, c)) ? CHANGED : SAME);
    add_removed(r);
  }
  return {
    ...comparison, length, rows, ref_rows, status, counts,
    only_new: table.columns.filter((_, c) => ref_columns[c] < 0).map(column => column.name),
    only_ref: ref.columns.filter(column => column_index(table, column.name) < 0).map(column => column.name),
  };
};
