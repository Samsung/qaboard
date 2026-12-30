// The numbers of a matrix (or of a list), like a small spreadsheet: click or move to a cell and type. The keys are those
// of spreadsheets: arrows, Tab, Enter, F2, Shift to select, Ctrl+Space a column, Shift+Space a row, Ctrl+C and Ctrl+V
// (as tab-separated text, to and from real spreadsheets). What's typed with several cells selected goes in all of them.
import { useEffect, useRef, useState } from "react";

import { check_value, format_value, is_number_text } from "../components/tuning/values";

const most_columns = 32, most_cells = 1024;
const rows_of = ({ shape }, value) => shape?.length === 1 ? [value] : value;
/** Lists and matrices of numbers, unless they're huge or don't have the shape they should: those are written as JSON */
export const fits_table = (param, value) => {
  const { type, shape } = param;
  if (!['Integer', 'Real'].includes(type) || ![1, 2].includes(shape?.length)) return false;
  const [rows, columns] = shape.length === 1 ? [1, shape[0]] : shape;
  return rows > 0 && columns > 0 && columns <= most_columns && rows * columns <= most_cells && Array.isArray(value)
    && rows_of(param, value).length === rows && rows_of(param, value).every(row => Array.isArray(row) && row.length === columns);
};

// A, B... Z, AA, AB...
const letters = column => column < 26 ? String.fromCharCode(65 + column) : letters(Math.floor(column / 26) - 1) + letters(column % 26);
const text_of = cell => typeof cell === 'string' ? cell : format_value(cell);
const read = text => is_number_text(text) ? Number(text) : text.trim();
const clamp = (value, count) => Math.max(0, Math.min(count - 1, value));
// what's between the two corners of a selection
const within = ({ from, to }, row, column) => row >= Math.min(from[0], to[0]) && row <= Math.max(from[0], to[0])
  && column >= Math.min(from[1], to[1]) && column <= Math.max(from[1], to[1]);

export const MatrixTable = ({ param, label, value, readonly, onChange }) => {
  const rows = rows_of(param, value);
  const [height, width] = [rows.length, rows[0].length];
  // the cell people are on is `from`; Shift and the pointer move `to`
  const [selection, setSelection] = useState({ from: [0, 0], to: [0, 0] });
  const [active, setActive] = useState(false);   // the focus is in the table: the selection shows
  const [draft, setDraft] = useState(null);      // what's being typed
  const table = useRef(null);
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
    setSelection({ from, to });
  };
  const change = cell_of => {
    const changed = rows.map((row, i) => row.map((cell, j) => cell_of(i, j) ?? cell));
    onChange(param.shape.length === 1 ? changed[0] : changed);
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
    if (draft.trim() !== '') change((i, j) => within(selection, i, j) ? read(draft) : undefined);
  };
  const cancel = () => {
    typing.current = false;
    setDraft(null);
    should_focus.current = true;
  };

  const { from: [row, column], to } = selection;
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
      if (next < 0 || next >= width * height) return;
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
    if (key === 'Home' || key === 'End') return done(), go([row, key === 'Home' ? 0 : width - 1]);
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
    event.clipboardData.setData('text/plain', rows.map((cells, i) => cells.filter((_, j) => within(selection, i, j)).map(text_of).join('\t')).filter((_, i) => within(selection, i, column)).join('\n'));
  };
  const onPaste = event => {
    if (draft !== null || readonly) return;
    event.preventDefault();
    const pasted = event.clipboardData.getData('text/plain').replace(/\r?\n$/, '').split(/\r?\n/).map(line => line.split('\t'));
    const one = pasted.length === 1 && pasted[0].length === 1;
    const [top, left] = [Math.min(row, to[0]), Math.min(column, to[1])];
    const text = (i, j) => one ? (within(selection, i, j) ? pasted[0][0] : undefined) : pasted[i - top]?.[j - left];
    change((i, j) => text(i, j)?.trim() ? read(text(i, j)) : undefined);
    if (!one) setSelection({ from: [top, left], to: [clamp(top + pasted.length - 1, height), clamp(left + pasted[0].length - 1, width)] });
  };

  const several = row !== to[0] || column !== to[1];
  const is_on = (i, j) => active && within(selection, i, j);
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
    onFocus={() => setActive(true)}
    onBlur={event => {
      if (event.currentTarget.contains(event.relatedTarget)) return;
      save();
      // (not when a cell's own field closes: the cell takes the focus back)
      if (!should_focus.current) setActive(false);
    }}
  >
    <thead><tr>
      <th scope="col"><button type="button" tabIndex={-1} aria-label="Select all" onClick={() => go([0, 0], [height - 1, width - 1])}/></th>
      {rows[0].map((_, j) => <th key={j} scope="col" data-on={active && j >= Math.min(column, to[1]) && j <= Math.max(column, to[1]) || undefined}>
        <button type="button" tabIndex={-1} title="Select the column (Ctrl+Space)" onClick={() => go([0, j], [height - 1, j])}>{letters(j)}</button>
      </th>)}
    </tr></thead>
    <tbody>{rows.map((cells, i) => <tr key={i}>
      <th scope="row" data-on={active && i >= Math.min(row, to[0]) && i <= Math.max(row, to[0]) || undefined}>
        <button type="button" tabIndex={-1} title="Select the row (Shift+Space)" onClick={() => go([i, 0], [i, width - 1])}>{i + 1}</button>
      </th>
      {cells.map((cell, j) => {
        const is_here = i === row && j === column;
        return <td
          key={j}
          tabIndex={is_here ? 0 : -1}
          aria-label={`${label}, row ${i + 1}, column ${letters(j)}: ${text_of(cell)}`}
          aria-selected={is_on(i, j)}
          aria-invalid={!readonly && !!check_value(cell, { type: param.type, min: param.min, max: param.max }) || undefined}
          data-here={active && several && is_here || undefined}
          onPointerDown={event => {
            if (event.button !== 0 || (is_here && draft !== null)) return;
            // on touch screens, the finger's next moves scroll
            if (event.target.hasPointerCapture?.(event.pointerId)) event.target.releasePointerCapture(event.pointerId);
            save();
            if (event.shiftKey) {
              event.preventDefault();
              setSelection({ from: [row, column], to: [i, j] });
            } else go([i, j]);
          }}
          onPointerEnter={event => { if (event.buttons === 1 && active && draft === null && event.pointerType === 'mouse') setSelection({ from: [row, column], to: [i, j] }); }}
          onDoubleClick={() => { if (draft === null) edit(text_of(cell)); }}
        >
          {/* (the number stays under the field: the column keeps its width) */}
          <span>{text_of(cell)}</span>
          {is_here && draft !== null && <input
            autoFocus
            className="qa-sim-typing"
            type="text"
            inputMode="decimal"
            spellCheck={false}
            aria-label={`${label}, row ${i + 1}, column ${letters(j)}`}
            value={draft}
            onChange={event => setDraft(event.target.value)}
          />}
        </td>;
      })}
    </tr>)}</tbody>
  </table></div>;
};
