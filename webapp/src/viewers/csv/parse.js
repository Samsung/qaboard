// Reads tables saved as text: CSV, TSV, and the columns of numbers simulators write (.xvg, .dat). Pure JS.
//
// Files come from any tool, so nothing is assumed: the separator, the header, a row of units under it, the lines before
// the table and the comments are found from the first lines. A file that isn't a table throws, with why.
//
// Big files: the text is read a slice at a time, so that the page never freezes. Numbers are kept in typed arrays, and
// what the file says ("6.10", "0007") is read again from the text for the cells on screen (cell_text): a million rows
// don't make millions of strings.

// why an empty file isn't a table: the viewer says it in its own words
export const EMPTY = 'it is empty';

const SAMPLE_LINES = 60;
const SEPARATORS = [',', '\t', ';', '|'];
export const SPACES = ' '; // one or more
const SLICE_MS = 25;

const MISSING = /^(|na|n\/a|nan|null|none|nil|-|--|\?)$/i;
const INFINITE = /^([-+]?)inf(inity)?$/i;
const DATE = /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}([.,]\d+)?)?\s?(Z|[-+]\d{2}(:?\d{2})?)?)?$/;
// Comments. Xmgrace files (.xvg, from GROMACS) also have commands, and a line between data sets
const COMMENT = /^\s*(#|%|\/\/)/;
const GRACE = /^\s*[@&]/;

const is_missing = text => MISSING.test(text);

// A cell's number: NaN when it's missing, undefined when it's a text. decimal_comma: "3,14"
export const to_number = (text, decimal_comma = false) => {
  const cell = text.trim();
  const code = cell.charCodeAt(0);
  // digits, and + , - .
  if ((code >= 48 && code <= 57) || (code >= 43 && code <= 46)) {
    const value = Number(decimal_comma ? cell.replace(',', '.') : cell);
    if (value === value) return value;
  }
  if (is_missing(cell)) return NaN;
  const infinite = INFINITE.exec(cell);
  return infinite ? (infinite[1] === '-' ? -Infinity : Infinity) : undefined;
};
const is_number = (text, decimal_comma) => !is_missing(text.trim()) && to_number(text, decimal_comma) !== undefined;

// The cells of a line. Quoted ones can have the separator, new lines, and quotes written twice
export const split_line = (line, separator) => {
  if (separator === SPACES && !line.includes('"')) return line.trim().split(/\s+/);
  if (!line.includes('"')) return line.split(separator);
  const is_separator = separator === SPACES ? c => c === ' ' || c === '\t' : c => c === separator;
  const text = separator === SPACES ? line.trim() : line;
  const cells = [];
  let i = 0;
  while (true) {
    let start = i;
    while (text[start] === ' ') start++;
    let cell = '';
    if (text[start] === '"') {
      i = start + 1;
      while (i < text.length) {
        const end = text.indexOf('"', i);
        if (end < 0) { cell += text.slice(i); i = text.length; break; }
        cell += text.slice(i, end);
        i = end + 1;
        if (text[i] !== '"') break;
        cell += '"';
        i++;
      }
    }
    const from = i;
    while (i < text.length && !is_separator(text[i])) i++;
    cell += text.slice(from, i);
    cells.push(cell);
    if (i >= text.length) return cells;
    i++;
    if (separator === SPACES) while (is_separator(text[i])) i++;
  }
};

const count_quotes = (text, from, to) => {
  let count = 0;
  for (let i = text.indexOf('"', from); i >= 0 && i < to; i = text.indexOf('"', i + 1)) count++;
  return count;
};
// Where the line that starts at `from` ends: new lines in quotes don't end it. A quote alone (5" pipes) isn't one
const MAX_QUOTED_LINES = 200;
const line_end = (text, from, has_quotes) => {
  const next = at => {
    const end = text.indexOf('\n', at);
    return end < 0 ? text.length : end;
  };
  const first = next(from);
  if (!has_quotes) return first;
  let end = first;
  let quotes = count_quotes(text, from, end);
  for (let lines = 0; quotes % 2 === 1; lines++) {
    if (end >= text.length || lines > MAX_QUOTED_LINES) return first;
    const more = next(end + 1);
    quotes += count_quotes(text, end, more);
    end = more;
  }
  return end;
};
const line_at = (text, from, end) => text.slice(from, text.charCodeAt(end - 1) === 13 ? end - 1 : end);

const most_common = list => {
  const counts = new Map();
  for (const value of list) counts.set(value, (counts.get(value) ?? 0) + 1);
  return [...counts].reduce((best, entry) => entry[1] > best[1] ? entry : best, [undefined, 0]);
};

const DECIMAL_COMMA = /^\s*[-+]?\d+,\d+\s*$/;
// The separator that cuts the lines in the same number of cells, at least two
const find_separator = (lines, path) => {
  const candidates = /\.tsv$/i.test(path ?? '') ? ['\t', ...SEPARATORS.filter(s => s !== '\t')] : SEPARATORS;
  let best = null;
  for (const separator of candidates) {
    const [width, count] = most_common(lines.map(line => split_line(line, separator).length));
    if (width >= 2 && (!best || count > best.count)) best = { separator, width, count };
  }
  // "M1;20,67;1,847": commas cut these lines as evenly, in the middle of the numbers
  if (best?.separator === ',') {
    for (const separator of SEPARATORS.filter(s => s !== ',')) {
      const cells = lines.map(line => split_line(line, separator));
      const [width, count] = most_common(cells.map(row => row.length));
      if (width >= 2 && count >= best.count && cells.some(row => row.some(cell => DECIMAL_COMMA.test(cell)))) {
        best = { separator, width, count };
        break;
      }
    }
  }
  if (best && best.count >= lines.length * 0.6) return best;
  // spaces separate words too: only for numbers
  const cells = lines.map(line => split_line(line, SPACES));
  const [width, count] = most_common(cells.filter(row => row.filter(cell => is_number(cell)).length > row.length / 2).map(row => row.length));
  if (width >= 2 && count >= Math.max(1, lines.length * 0.6)) return { separator: SPACES, width, count };
  return best;
};

// "Voltage (V)", "voltage [V]" => "V"
const unit_in = name => /(?:\s\(|\s?\[)([^()[\]]{1,12})[)\]]$/.exec(name)?.[1];
const clean_unit = text => text.trim().replace(/^[[(](.*)[\])]$/, '$1');

const unique_names = names => {
  const seen = new Map();
  return names.map((name, i) => {
    const wanted = name.trim() || `Column ${i + 1}`;
    const count = (seen.get(wanted) ?? 0) + 1;
    seen.set(wanted, count);
    return count > 1 ? `${wanted} (${count})` : wanted;
  });
};

// Xmgrace's names: @ s0 legend "Potential", @ xaxis label "Time (ps)"
const grace_names = (comments, width) => {
  const names = Array.from({ length: width }, () => '');
  for (const line of comments) {
    const legend = /^\s*@\s*s(\d+)\s+legend\s+"(.*)"/.exec(line);
    if (legend && Number(legend[1]) + 1 < width) names[Number(legend[1]) + 1] = legend[2];
    const label = /^\s*@\s*(x|y)axis\s+label\s+"(.*)"/.exec(line);
    if (label?.[1] === 'x') names[0] = label[2];
    if (label?.[1] === 'y' && width === 2 && !names[1]) names[1] = label[2];
  }
  return names.some(Boolean) ? names : null;
};

// What the first lines say: { separator, width, names, units, start: where the first row is, before: lines not shown }
const read_head = (text, { path, has_quotes }) => {
  const lines = [];
  for (let from = 0; from < text.length && lines.length < SAMPLE_LINES * 4;) {
    const end = line_end(text, from, has_quotes);
    lines.push({ from, end, text: line_at(text, from, end) });
    from = end + 1;
  }
  const filled = lines.filter(line => line.text.trim());
  const is_grace = filled.some(line => /^\s*@\s*(s\d+|[xy]axis|title|type|view)\b/i.test(line.text));
  const is_comment = line => COMMENT.test(line.text) || (is_grace && GRACE.test(line.text));
  const content = filled.filter(line => !is_comment(line)).slice(0, SAMPLE_LINES);
  if (content.length === 0) throw new Error('it has no rows');
  const { separator, width } = find_separator(content.slice(-Math.max(3, Math.ceil(content.length * 0.7))).map(line => line.text), path) ?? {};
  if (!separator) throw new Error('its lines have no columns');

  const cells = line => split_line(line.text, separator);
  // before the table: a title, the instrument's settings...
  let first = content.findIndex((line, i) => cells(line).length === width && !(i === 0 && /^sep=.$/.test(line.text)));
  // R writes no name for the rows' names
  const unnamed = first > 0 && cells(content[first - 1]).length === width - 1 && width > 2 && cells(content[first - 1]).every(cell => cell && !is_number(cell));
  if (unnamed) first--;
  const rows = content.slice(first).map(line => ({ ...line, cells: cells(line) })).filter((row, i) => row.cells.length === width || (unnamed && i === 0));
  if (unnamed) rows[0].cells = ['', ...rows[0].cells];

  const all = rows.flatMap(row => row.cells);
  const decimal_comma = separator !== ',' && all.some(cell => DECIMAL_COMMA.test(cell)) && !all.some(cell => /^\s*[-+]?\d+\.\d+\s*$/.test(cell));
  const number_at = (row, c) => is_number(row.cells[c] ?? '', decimal_comma);
  const text_at = (row, c) => !number_at(row, c) && !is_missing((row.cells[c] ?? '').trim());
  // a column of numbers from this row on
  const numbers_from = (r, c) => rows.slice(r).some(row => number_at(row, c)) && !rows.slice(r).some(row => text_at(row, c));
  const columns = Array.from({ length: width }, (_, c) => c);

  const comments = lines.filter(line => line.text.trim() && is_comment(line) && line.from < rows[0].from).map(line => line.text);
  // "# time voltage": a header, as a comment
  const commented = comments.length > 0 ? split_line(comments.at(-1).replace(COMMENT, ''), separator) : [];
  const grace = is_grace ? grace_names(comments, width) : null;
  const no_number = !columns.some(c => number_at(rows[0], c));
  const is_header = unnamed || (!grace && (no_number
    ? rows.length > 1 || !(commented.length === width)
    : columns.some(c => text_at(rows[0], c) && numbers_from(1, c))));
  // under "# time voltage", a first row without numbers is data
  const names_in_comment = !is_header && !grace && commented.length === width && !commented.some(cell => is_number(cell));
  const names = is_header ? rows[0].cells : grace ?? (names_in_comment ? commented.map((name, i) => name.trim() || (i === 0 ? '#' : '')) : null);

  let next = is_header ? 1 : 0;
  // a row of units under the names
  const units_row = is_header && rows.length > 2 && !columns.some(c => number_at(rows[1], c)) && columns.some(c => text_at(rows[1], c) && numbers_from(2, c))
    && rows[1].cells.every(cell => cell.trim().length <= 16);
  const units = units_row ? rows[1].cells.map(clean_unit) : null;
  if (units_row) next = 2;
  return {
    separator, width, decimal_comma, is_grace,
    names: unique_names(names ?? columns.map(() => '')),
    has_names: !!names,
    units,
    start: rows[next]?.from ?? text.length,
    before: content.slice(0, first).length,
  };
};


const grown = array => {
  const larger = new array.constructor(array.length * 2);
  larger.set(array);
  return larger;
};
const pause = () => new Promise(resolve => { setTimeout(resolve); });

// => { columns: [{ name, unit, kind: 'number' | 'date' | 'text', values }], length: rows, before, uneven, ... }
//    values: a Float64Array for numbers (NaN: missing), else texts
// partial: only the start of the file was read: its last line may be cut. path: for its extension
// signal: stops reading when aborted
export const read_table = async (text_, { path, partial = false, signal } = {}) => {
  let text = text_.charCodeAt(0) === 0xFEFF ? text_.slice(1) : text_;
  if (partial) text = text.slice(0, text.lastIndexOf('\n') + 1);
  if (!/\S/.test(text)) throw new Error(EMPTY);
  if (text.slice(0, 2000).includes('\0')) throw new Error('it is a binary file');
  // files of old Macs
  if (!text.includes('\n') && text.includes('\r')) text = text.replaceAll('\r', '\n');
  const has_quotes = text.includes('"');
  const head = read_head(text, { path, has_quotes });
  const { separator, width, decimal_comma, is_grace } = head;

  let capacity = 1024;
  let starts = new Uint32Array(capacity);
  let ends = new Uint32Array(capacity);
  let length = 0;
  let uneven = 0;
  const builders = Array.from({ length: width }, () => ({ is_text: false, numbers: new Float64Array(capacity), texts: null }));
  const row_cells = r => split_line(line_at(text, starts[r], ends[r]), separator);

  let since = performance.now();
  for (let from = head.start, line = 0; from < text.length; line++) {
    if ((line & 1023) === 0 && performance.now() - since > SLICE_MS) {
      await pause();
      signal?.throwIfAborted();
      since = performance.now();
    }
    const end = line_end(text, from, has_quotes);
    const content = line_at(text, from, end);
    const start = from;
    from = end + 1;
    if (!content || !content.trim() || (is_grace && GRACE.test(content))) continue;
    const cells = split_line(content, separator);
    if (cells.length !== width) {
      if (COMMENT.test(content)) continue;
      uneven++;
    }
    if (length === capacity) {
      capacity *= 2;
      starts = grown(starts);
      ends = grown(ends);
      for (const builder of builders) if (!builder.is_text) builder.numbers = grown(builder.numbers);
    }
    starts[length] = start;
    ends[length] = end;
    for (let c = 0; c < width; c++) {
      const cell = cells[c] ?? '';
      const builder = builders[c];
      if (builder.is_text) {
        builder.texts.push(cell);
        continue;
      }
      const value = to_number(cell, decimal_comma);
      if (value !== undefined) {
        builder.numbers[length] = value;
        continue;
      }
      // not a column of numbers after all
      builder.is_text = true;
      builder.texts = [];
      for (let r = 0; r < length; r++) builder.texts.push(row_cells(r)[c] ?? '');
      builder.texts.push(cell);
      builder.numbers = null;
    }
    length++;
  }
  if (length === 0) throw new Error('it has no rows');
  if (uneven > Math.max(1, length * 0.1)) throw new Error('its lines have different numbers of columns');

  const columns = builders.map((builder, c) => {
    const name = head.names[c];
    const unit = head.units?.[c] || unit_in(name);
    // nothing in it: not numbers
    const is_empty = !builder.is_text && !has_value(builder.numbers, length);
    if (!builder.is_text && !is_empty) return { name, unit, kind: 'number', values: builder.numbers.subarray(0, length) };
    const values = builder.texts ?? Array.from({ length }, (_, r) => row_cells(r)[c] ?? '');
    const sample = values.slice(0, 50).filter(value => value.trim());
    return { name, unit, kind: sample.length > 0 && sample.every(value => DATE.test(value.trim())) ? 'date' : 'text', values };
  });
  return { columns, length, before: head.before, uneven, has_names: head.has_names, row_cells };
};

const has_value = (numbers, length) => {
  for (let r = 0; r < length; r++) if (numbers[r] === numbers[r]) return true;
  return false;
};

// What the file says in a cell, e.g. "6.10", whose value is 6.1
let last = null;
export const cell_text = (table, r, c) => {
  const column = table.columns[c];
  if (column.kind !== 'number') return column.values[r];
  // cells are drawn a row at a time
  if (last?.table !== table || last.r !== r) last = { table, r, cells: table.row_cells(r) };
  return (last.cells[c] ?? '').trim();
};

export const column_index = (table, name) => {
  const exact = table.columns.findIndex(column => column.name === name);
  if (exact >= 0 || name === undefined || name === null) return exact;
  // "voltage" for "Voltage (V)": what people write without looking at the file
  const plain = text => String(text).trim().toLowerCase().replace(/\s*[[(][^\])]*[\])]$/, '');
  return table.columns.findIndex(column => plain(column.name) === plain(name));
};
