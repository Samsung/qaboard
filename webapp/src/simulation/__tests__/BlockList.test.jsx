/**
 * The list of blocks of a simulation: its sub-chains.
 * Run with: cd webapp && npm test -- simulation
 */
import { fireEvent, render, screen } from '@testing-library/react';

import { BlockList } from '../BlockList';

const at = (path, more) => ({ path, id: path.join('/'), name: path.at(-1), enabled: true, inputs: [{ name: 'main' }], outputs: [{ name: 'main' }], bypass: `${path.at(-1)}.bypass`, ...more });
const blocks = [at(['sensor']), at(['FE', 'denoise']), at(['FE', 'sharpen']), at(['color'])];
const show = props => {
  const calls = { onSelect: vi.fn(), onStop: vi.fn(), onBypass: vi.fn() };
  render(<BlockList blocks={blocks} has_streams selected={0} edited_blocks={new Set()} {...calls} {...props}/>);
  return calls;
};
const names = () => [...document.querySelectorAll('tbody tr')].map(row => `${row.querySelector('.qa-sim-number').textContent} ${row.querySelector('.qa-sim-name').textContent}`);
const button = name => screen.getByRole('button', { name });

it('opens and closes a sub-chain', () => {
  show({ selected: 1 });
  expect(names()).toEqual(['1 sensor', '2 FE', '2.1 denoise', '2.2 sharpen', '3 color']);
  fireEvent.click(button('FE'));
  expect(names()).toEqual(['1 sensor', '2 FE', '3 color']);
  expect(button('FE')).toHaveAttribute('aria-expanded', 'false');
  // it stands for the block selected in it
  expect(button('FE').closest('tr')).toHaveAttribute('data-selected');
  fireEvent.click(button('FE'));
  expect(names()).toHaveLength(5);
});

it('stops after a sub-chain, and bypasses all of it', () => {
  const { onStop, onBypass } = show();
  fireEvent.click(button('Stop after FE'));
  expect(onStop).toHaveBeenCalledWith(blocks[2]);
  fireEvent.click(button('Bypass FE'));
  expect(onBypass).toHaveBeenCalledWith([blocks[1], blocks[2]], true);
});

it('leaves no block selected with a second click, or Escape', () => {
  const { onSelect } = show({ selected: 3 });
  fireEvent.click(button('sensor'));
  expect(onSelect).toHaveBeenLastCalledWith(0);
  fireEvent.click(button('color'), { detail: 1 });
  expect(onSelect).toHaveBeenLastCalledWith(null);
  onSelect.mockClear();
  fireEvent.click(button('color'), { detail: 2 });
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.keyDown(button('color'), { key: 'Escape' });
  expect(onSelect).toHaveBeenLastCalledWith(null);
});

it('goes over a closed sub-chain with the arrow keys', () => {
  const { onSelect } = show();
  fireEvent.keyDown(button('sensor'), { key: 'ArrowDown' });
  expect(onSelect).toHaveBeenLastCalledWith(1);
  fireEvent.click(button('FE'));
  fireEvent.keyDown(button('sensor'), { key: 'ArrowDown' });
  expect(onSelect).toHaveBeenLastCalledWith(3);
});

it('puts the + and - of sub-chains with the signs, and a star on what changed', () => {
  show({ edited_blocks: new Set(['color']) });
  const signs = [...document.querySelectorAll('tbody tr')].map(row => !!row.querySelector('.qa-sim-gutter [data-sign="fold"]'));
  expect(signs).toEqual([false, true, false, false, false]);
  expect(screen.getByRole('img', { name: 'Changed' }).closest('tr')).toHaveAttribute('data-block', 'color');
});

it('keeps the columns as wide when a sub-chain closes', () => {
  show();
  const widths = () => document.querySelector('.qa-sim-widths').textContent;
  const open = widths();
  expect(open).toContain('denoise');
  fireEvent.click(button('FE'));
  expect(widths()).toBe(open);
});
