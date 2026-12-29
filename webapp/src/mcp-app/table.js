// What the app's tables do with rows: filter, sort, export. Columns: { key, name, value: row => what it's sorted, filtered
// and copied by, numeric? }
import { text } from "./format";

const CONDITION = /^(.+?)(<=|>=|!=|=|<|>)(.+)$/;
const COMPARE = { "<": (a, b) => a < b, ">": (a, b) => a > b, "<=": (a, b) => a <= b, ">=": (a, b) => a >= b, "=": (a, b) => a === b, "!=": (a, b) => a !== b };

// Rows that match all the words of a filter, like the web app's: `night`, `-night` to exclude, `psnr<30`, `denoise=2`. A
// condition on a column we don't have is a word: inputs may have an = in their names
export function rowFilter(query, columns) {
  const tests = query.toLowerCase().split(/\s+/).filter(Boolean).map(word => {
    const excludes = word.length > 1 && word.startsWith("-");
    const wanted = excludes ? word.slice(1) : word;
    const [, name, operator, value] = CONDITION.exec(wanted) ?? [];
    const column = name && columns.find(c => [c.key, c.name].some(n => text(n).toLowerCase() === name));
    let test = row => columns.some(c => !c.numeric && text(c.value(row)).toLowerCase().includes(wanted));
    if (column) {
      const number = Number(value);
      test = Number.isNaN(number)
        ? row => COMPARE[operator](text(column.value(row)).toLowerCase(), value)
        : row => { const v = column.value(row); return v !== null && v !== undefined && v !== "" && COMPARE[operator](Number(v), number); };
    }
    return excludes ? row => !test(row) : test;
  });
  return row => tests.every(test => test(row));
}

const collator = new Intl.Collator("en", { numeric: true });
// Rows without a value are last, whichever way
export function sortRows(rows, column, descending) {
  if (!column) return rows;
  const value = column.sort ?? column.value;
  const keyed = rows.map((row, i) => ({ row, i, v: value(row) }));
  const missing = v => v === null || v === undefined || v === "" || (typeof v === "number" && Number.isNaN(v));
  keyed.sort((a, b) => {
    if (missing(a.v) || missing(b.v)) return missing(a.v) - missing(b.v) || a.i - b.i;
    const order = typeof a.v === "number" && typeof b.v === "number" ? a.v - b.v : collator.compare(text(a.v), text(b.v));
    return (descending ? -order : order) || a.i - b.i;
  });
  return keyed.map(({ row }) => row);
}

// For spreadsheets. A cell that starts like a formula is text there: names come from whoever sent the results
const cell = value => {
  const string = text(value).replace(/[\t\r\n]+/g, " ");
  return typeof value !== "number" && /^[=+@-]/.test(string) && Number.isNaN(Number(string)) ? `'${string}` : string;
};
export const asTSV = (columns, rows) => [columns.map(c => cell(c.name)), ...rows.map(row => columns.map(c => cell(c.value(row))))].map(cells => cells.join("\t")).join("\n");
