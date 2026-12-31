/**
 * The matrices of a simulation's parameters: a small spreadsheet.
 * Run with: cd webapp && npm test -- simulation
 */
import { useEffect, useState } from 'react';
import { createEvent, fireEvent, render, screen } from '@testing-library/react';

import { MatrixTable, fits_table } from '../MatrixTable';

const param = { type: 'Real', shape: [2, 3], min: -4, max: 4 };
let value;
const Table = ({ start, ...props }) => {
  const [shown, setShown] = useState(start);
  useEffect(() => { value = shown; }, [shown]);
  return <MatrixTable param={param} label="matrix" value={shown} onChange={setShown} {...props}/>;
};
const show = (props = {}) => render(<Table start={[[1, 2, 3], [4, 0, 1]]} {...props}/>);
const cells = () => screen.getAllByRole('cell');
const click = index => {
  fireEvent.pointerDown(cells()[index], { button: 0 });
};
const press = (key, more) => fireEvent.keyDown(document.activeElement, { key, ...more });
const type = text => {
  press(text[0]);
  fireEvent.change(document.activeElement, { target: { value: text } });
};
const selected = () => cells().flatMap((cell, i) => cell.getAttribute('aria-selected') === 'true' ? [i] : []);
const clipboard = (name, text) => {
  const data = { getData: () => text, setData: vi.fn() };
  fireEvent(document.activeElement, createEvent[name](document.activeElement, { clipboardData: data }));
  return data.setData.mock.calls[0]?.[1];
};

it('types from cell to cell with Tab, and down with Enter', () => {
  show();
  click(0);
  type('0.5');
  press('Tab');
  expect(value).toEqual([[0.5, 2, 3], [4, 0, 1]]);
  expect(document.activeElement).toBe(cells()[1]);
  type('-1');
  press('Enter');
  expect(value[0]).toEqual([0.5, -1, 3]);
  expect(document.activeElement).toBe(cells()[4]);
});

it('Escape keeps the number, and so does an empty field', () => {
  show();
  click(1);
  type('7');
  press('Escape');
  press('Delete');
  press('Enter');
  expect(value[0]).toEqual([1, 2, 3]);
});

it('Tab leaves after the last cell', () => {
  show();
  click(5);
  expect(press('Tab')).toBe(true);
  click(4);
  expect(press('Tab')).toBe(false);
});

it('selects rows and columns, and changes all their cells', () => {
  show();
  click(1);
  press(' ', { ctrlKey: true });
  expect(selected()).toEqual([1, 4]);
  type('9');
  press('Enter');
  expect(value).toEqual([[1, 9, 3], [4, 9, 1]]);
  click(4);
  press(' ', { shiftKey: true });
  expect(selected()).toEqual([3, 4, 5]);
  fireEvent.click(screen.getByRole('button', { name: 'A' }));
  expect(selected()).toEqual([0, 3]);
  click(0);
  press('ArrowRight', { shiftKey: true });
  expect(selected()).toEqual([0, 1]);
});

it('copies and pastes like spreadsheets', () => {
  show();
  click(0);
  press('a', { ctrlKey: true });
  expect(clipboard('copy')).toBe('1\t2\t3\n4\t0\t1');
  click(1);
  // what doesn't fit is left out
  clipboard('paste', '5\t6\t7\r\n8\t9\t10\r\n');
  expect(value).toEqual([[1, 5, 6], [4, 8, 9]]);
});

it('read-only: moves and copies only', () => {
  show({ readonly: true });
  click(0);
  press('5');
  clipboard('paste', '5');
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(value[0]).toEqual([1, 2, 3]);
});

it('shows lists as one row', () => {
  show({ param: { type: 'Integer', shape: [3] }, start: [1, 2, 3] });
  click(2);
  type('4');
  press('Enter');
  expect(value).toEqual([1, 2, 4]);
});

it('writes long lists on several lines', () => {
  show({ param: { type: 'Integer', shape: [1, 20] }, start: [Array.from({ length: 20 }, (_, i) => i)] });
  expect(screen.getAllByRole('row')).toHaveLength(4);
  // from a line to the next
  click(7);
  press('Tab');
  type('80');
  press('Enter');
  expect(value[0][8]).toBe(80);
  // pasted numbers follow each other, whatever their lines
  click(18);
  clipboard('paste', '1\n2\n3');
  expect(value).toHaveLength(1);
  expect(value[0].slice(17)).toEqual([17, 1, 2]);
  // under the short last line
  click(13);
  press('ArrowRight');
  press('ArrowDown');
  expect(document.activeElement).toBe(cells()[19]);
});

it('is for numbers that have the shape they should', () => {
  expect(fits_table(param, [[1, 2, 3], [4, 0, 1]])).toBe(true);
  expect(fits_table(param, [[1, 2], [4, 0]])).toBe(false);
  expect(fits_table(param, '[[1')).toBe(false);
  expect(fits_table({ type: 'String', shape: [1] }, ['a'])).toBe(false);
  expect(fits_table({ type: 'Real', shape: [256] }, Array(256).fill(0))).toBe(true);
  expect(fits_table({ type: 'Real', shape: [5000] }, Array(5000).fill(0))).toBe(false);
});
