// The numbers of a matrix (or of a list), like a small spreadsheet: click or move to a cell and type. The keys are those
// of spreadsheets: arrows, Tab, Enter, F2, Shift to select, Ctrl+Space a column, Shift+Space a row, Ctrl+C and Ctrl+V
// (as tab-separated text, to and from real spreadsheets). What's typed with several cells selected goes in all of them.
//
// Any size fits: large tables scroll under their titles, and long lists (e.g. a curve's 256 points) go on several lines.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { check_value, format_value, is_number_text } from "../components/tuning/values";

const most_columns = 64, most_cells = 4096;
// a list longer than this goes on several lines, of as many numbers as there's room for
const most_on_a_line = 12, lengths = [16, 8, 4];
const rows_of = ({ shape }, value) => shape?.length === 1 ? [value] : value;
const size_of = ({ shape }) => shape.length === 1 ? [1, shape[0]] : shape;
/** Lists and matrices of numbers, unless they're huge or don't have the shape they should: those are written as JSON */
export const fits_table = (param, value) => {
  const { type, shape } = param;
  if (!['Integer', 'Real'].includes(type) || ![1, 2].includes(shape?.length)) return false;
  const [rows, columns] = size_of(param);
  return rows > 0 && columns > 0 && (rows === 1 || columns <= most_columns) && rows * columns <= most_cells && Array.isArray(value)
    && rows_of(param, value).length === rows && rows_of(param, value).every(row => Array.isArray(row) && row.length === columns);
};
/** "17 × 17", for those too large to count at a glance */
export const size_label = param => {
  const [rows, columns] = size_of(param);
  return rows * columns > 36 ? `${rows} × ${columns}` : null;
};
const lines_of = (list, per_line) => Array.from({ length: Math.ceil(list.length / per_line) }, (_, i) => list.slice(i * per_line, (i + 1) * per_line));

const usePerLine = (ref, list) => {
  const [room, setRoom] = useState(null);
  const enabled = list.length > most_on_a_line;
  useEffect(() => {
    if (!enabled || !globalThis.ResizeObserver) return;
    // (the row of the parameter: the table itself is as wide as its lines)
    const row = ref.current.closest('.qa-sim-param');
    if (!row) return;
    const observer = new ResizeObserver(([{ contentRect }]) => setRoom(contentRect.width));
    observer.observe(row);
    return () => observer.disconnect();
  }, [enabled, ref]);
  if (!enabled) return null;
  if (!room) return 8;
  // about 7px a character, 13 around them, and the titles of the lines
  const cell = Math.max(39, 13 + 7 * list.reduce((most, cell) => Math.max(most, text_of(cell).length), 0));
  return lengths.find(length => 45 + length * cell <= room) ?? lengths.at(-1);
};

// A, B... Z, AA, AB...
const letters = column => column < 26 ? String.fromCharCode(65 + column) : letters(Math.floor(column / 26) - 1) + letters(column % 26);
const text_of = cell => typeof cell === 'string' ? cell : format_value(cell);
const read = text => is_number_text(text) ? Number(text) : text.trim();
const clamp = (value, count) => Math.max(0, Math.min(count - 1, value));
// what's between the two corners of a selection
const within = ({ from, to }, row, column) => row >= Math.min(from[0], to[0]) && row <= Math.max(from[0], to[0])
  && column >= Math.min(from[1], to[1]) && column <= Math.max(from[1], to[1]);

// (on its own so that typing or moving draws only the rows it changes: a matrix may have thousands of cells.
// `first` and `last`: the columns selected in this row, `here`: the column people are on, `draft`: what they type there)
const Row = memo(({ index, cells, title, name_of, limits, readonly, on, first, last, here, stop, several, draft, onDraft }) => <tr>
  <th scope="row" data-on={on || undefined}><button type="button" tabIndex={-1} data-row={index} title="Select the row (Shift+Space)">{title}</button></th>
  {cells.map((cell, j) => {
    const name = name_of(index, j);
    return <td
      key={j}
      data-cell={`${index} ${j}`}
      tabIndex={j === stop ? 0 : -1}
      aria-label={`${name}: ${text_of(cell)}`}
      aria-selected={j >= first && j <= last}
      aria-invalid={(!readonly && !!check_value(cell, limits)) || undefined}
      data-here={(several && j === here) || undefined}
    >
      {/* (the number stays under the field: the column keeps its width) */}
      <span title={text_of(cell).length > 9 ? text_of(cell) : undefined}>{text_of(cell)}</span>
      {j === here && draft !== null && <input
        autoFocus
        className="qa-sim-typing"
        type="text"
        inputMode="decimal"
        spellCheck={false}
        aria-label={name}
        value={draft}
        onChange={event => onDraft(event.target.value)}
      />}
    </td>;
  })}
</tr>);

export const MatrixTable = ({ param, label, value, readonly, onChange }) => {
  const matrix = rows_of(param, value);
  const table = useRef(null);
  const per_line = usePerLine(table, matrix.length === 1 ? matrix[0] : []);
  const is_list = per_line !== null;
  const rows = is_list ? lines_of(matrix[0], per_line) : matrix;
  const [height, width, count] = [rows.length, rows[0].length, matrix.length * matrix[0].length];
  // (a list's last line may be short)
  const last_of = i => rows[i].length - 1;
  // the cell people are on is `from`; Shift and the pointer move `to`
  const [selection, setSelection] = useState({ from: [0, 0], to: [0, 0] });
  // (within the table: a narrower window makes a list's lines shorter)
  const inside = ([i, j]) => [clamp(i, height), clamp(j, width)];
  const { from: [row, column], to } = selection.from[1] < width && selection.to[1] < width && selection.from[0] < height && selection.to[0] < height ? selection
    : { from: inside(selection.from), to: inside(selection.to) };
  const [active, setActive] = useState(false);   // the focus is in the table: the selection shows
  const [draft, setDraft] = useState(null);      // what's being typed
  // a cell that closes its field doesn't save twice, by a key then by the focus leaving it
  const typing = useRef(false);
  const should_focus = useRef(false);
  useEffect(() => {
    if (!should_focus.current || draft !== null) return;
    should_focus.current = false;
    const cell = table.current.querySelector('td[tabindex="0"]');
    cell?.focus({ preventScroll: true });
    cell?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  });

  const go = (from, to = from) => {
    should_focus.current = true;
    setSelection({ from: [from[0], Math.min(from[1], last_of(from[0]))], to });
  };
  const change = cell_of => {
    const changed = rows.map((row, i) => row.map((cell, j) => cell_of(i, j) ?? cell));
    const list = is_list ? changed.flat() : changed[0];
    onChange(param.shape.length === 1 ? list : is_list ? [list] : changed);
  };
  const edit = text => {
    if (readonly) return;
    typing.current = true;
    setDraft(text);
  };
  const save = () => {
    if (!typing.current) return;
    typing.current = false;
    setDraft(null);
    if (draft.trim() !== '') change((i, j) => within({ from: [row, column], to }, i, j) ? read(draft) : undefined);
  };
  const cancel = () => {
    typing.current = false;
    setDraft(null);
    should_focus.current = true;
  };

  const onKeyDown = event => {
    const { key, shiftKey } = event;
    const control = event.ctrlKey || event.metaKey;
    const is_typing = draft !== null;
    const done = () => {
      event.preventDefault();
      event.stopPropagation();
    };
    if (is_typing && key === 'Escape') return done(), cancel();
    if (key === 'Tab') {
      const next = row * width + column + (shiftKey ? -1 : 1);
      if (is_typing) save();
      // out of the table after the last cell
      if (next < 0 || next >= count) return;
      return done(), go([Math.floor(next / width), next % width]);
    }
    if (key === 'Enter') {
      done();
      if (is_typing) save();
      return go([clamp(row + (shiftKey ? -1 : 1), height), column]);
    }
    if (is_typing) {
      // (the field's own keys, not the shortcuts of the images)
      event.stopPropagation();
      if (key !== 'ArrowUp' && key !== 'ArrowDown') return;
      save();
    }
    const move = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[key];
    if (move) {
      done();
      const start = shiftKey ? to : [row, column];
      const end = control ? [move[0] ? (move[0] > 0 ? height - 1 : 0) : start[0], move[1] ? (move[1] > 0 ? width - 1 : 0) : start[1]]
        : [clamp(start[0] + move[0], height), clamp(start[1] + move[1], width)];
      return shiftKey ? setSelection({ from: [row, column], to: end }) : go(end);
    }
    if (key === 'Home' || key === 'End') return done(), go([row, key === 'Home' ? 0 : last_of(row)]);
    if (key === ' ') {
      done();
      if (control) setSelection({ from: [0, column], to: [height - 1, column] });
      else if (shiftKey) setSelection({ from: [row, 0], to: [row, width - 1] });
      return;
    }
    if (control && key.toLowerCase() === 'a') return done(), setSelection({ from: [0, 0], to: [height - 1, width - 1] });
    if (key === 'F2') return done(), edit(text_of(rows[row][column]));
    if (key === 'Backspace' || key === 'Delete') return done(), edit('');
    if (key.length === 1 && !control && !event.altKey) return done(), edit(key);
  };
  const onCopy = event => {
    if (draft !== null) return;
    event.preventDefault();
    event.clipboardData.setData('text/plain', rows.map((cells, i) => cells.filter((_, j) => within({ from: [row, column], to }, i, j)).map(text_of).join('\t')).filter((_, i) => within({ from: [row, column], to }, i, column)).join('\n'));
  };
  const onPaste = event => {
    if (draft !== null || readonly) return;
    event.preventDefault();
    const pasted = event.clipboardData.getData('text/plain').replace(/\r?\n$/, '').split(/\r?\n/).map(line => line.split('\t'));
    const one = pasted.length === 1 && pasted[0].length === 1;
    const [top, left] = [Math.min(row, to[0]), Math.min(column, to[1])];
    const list = pasted.flat();
    const text = (i, j) => is_list && !one ? list[(i - row) * width + j - column] : one ? (within({ from: [row, column], to }, i, j) ? pasted[0][0] : undefined) : pasted[i - top]?.[j - left];
    change((i, j) => text(i, j)?.trim() ? read(text(i, j)) : undefined);
    if (!one && !is_list) setSelection({ from: [top, left], to: [clamp(top + pasted.length - 1, height), clamp(left + pasted[0].length - 1, width)] });
  };

  // the cells, and the titles that select a row or a column, by what's under the pointer
  const cell_at = event => event.target.closest?.('td')?.dataset.cell.split(' ').map(Number);
  const onPointerDown = event => {
    const cell = cell_at(event);
    if (!cell || event.button !== 0 || (draft !== null && cell[0] === row && cell[1] === column)) return;
    save();
    if (event.shiftKey) {
      event.preventDefault();
      setSelection({ from: [row, column], to: cell });
    } else go(cell);
  };
  const onPointerOver = event => {
    const cell = event.buttons === 1 && event.pointerType === 'mouse' && active && draft === null && cell_at(event);
    if (cell) setSelection({ from: [row, column], to: cell });
  };
  const onDoubleClick = event => {
    const cell = cell_at(event);
    if (cell && draft === null) edit(text_of(rows[cell[0]][cell[1]]));
  };
  const onClick = event => {
    const title = event.target.closest?.('th > button')?.dataset;
    if (!title) return;
    if (title.row) go([Number(title.row), 0], [Number(title.row), width - 1]);
    else if (title.column) go([0, Number(title.column)], [height - 1, Number(title.column)]);
    else go([0, 0], [height - 1, width - 1]);
  };

  const several = row !== to[0] || column !== to[1];
  const [top, bottom] = [Math.min(row, to[0]), Math.max(row, to[0])];
  const [left, right] = [Math.min(column, to[1]), Math.max(column, to[1])];
  const limits = useMemo(() => ({ type: param.type, min: param.min, max: param.max }), [param]);
  const name_of = useCallback((i, j) => is_list ? `${label}, ${i * per_line + j + 1}` : `${label}, row ${i + 1}, column ${letters(j)}`, [is_list, label, per_line]);
  return <div className="qa-sim-matrix"><table
    ref={table}
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-to-interactive-role -- cells take the focus and keys: https://www.w3.org/WAI/ARIA/apg/patterns/grid
    role="grid"
    aria-label={label}
    aria-multiselectable="true"
    aria-readonly={readonly || undefined}
    onKeyDown={onKeyDown}
    onCopy={onCopy}
    onPaste={onPaste}
    onPointerDown={onPointerDown}
    onPointerOver={onPointerOver}
    onDoubleClick={onDoubleClick}
    onClick={onClick}
    onFocus={() => setActive(true)}
    onBlur={event => {
      if (event.currentTarget.contains(event.relatedTarget)) return;
      save();
      // (not when a cell's own field closes: the cell takes the focus back)
      if (!should_focus.current) setActive(false);
    }}
  >
    <thead><tr>
      <th scope="col"><button type="button" tabIndex={-1} aria-label="Select all"/></th>
      {rows[0].map((_, j) => <th key={j} scope="col" data-on={(active && j >= left && j <= right) || undefined}>
        <button type="button" tabIndex={-1} data-column={j} title="Select the column (Ctrl+Space)">{is_list ? `+${j}` : letters(j)}</button>
      </th>)}
    </tr></thead>
    <tbody>{rows.map((cells, i) => {
      const on = active && i >= top && i <= bottom;
      return <Row
        key={i}
        index={i}
        cells={cells}
        title={is_list ? i * per_line + 1 : i + 1}
        on={on}
        first={on ? left : -1}
        last={on ? right : -1}
        here={active && i === row ? column : -1}
        stop={i === row ? column : -1}
        several={several}
        draft={i === row ? draft : null}
        onDraft={setDraft}
        {...{ name_of, limits, readonly }}
      />;
    })}</tbody>
  </table></div>;
};
