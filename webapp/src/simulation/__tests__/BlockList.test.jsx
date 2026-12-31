/**
 * The list of blocks of a simulation: its sub-chains.
 * Run with: cd webapp && npm test -- simulation
 */
import { act, fireEvent, render, screen } from '@testing-library/react';

import { BlockList, column_of, cut_middle, thin_row } from '../BlockList';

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

// where names are measured: 57px each, and 3 between two
describe('many streams', () => {
  const observers = [];
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback) { observers.push(callback); }
      observe(target) { queueMicrotask(() => observers.at(-1)([{ target: { dataset: target.dataset, offsetWidth: 400, children: [...target.children].map(({ textContent }) => Object.defineProperty(Object.assign(document.createElement('span'), { textContent }), 'offsetWidth', { value: textContent.length > 20 ? 150 : 57 })) } }])); }
      unobserve() {}
      disconnect() {}
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('asks for the room of lines of 3, and gives it to the side with the most', async () => {
    const names = count => Array.from({ length: count }, (_, i) => ({ name: `s${i}` }));
    const onNeed = vi.fn();
    render(<BlockList blocks={[{ id: 'a', path: ['a'], name: 'a', enabled: true, inputs: names(1), outputs: names(10) }]} has_streams selected={-1} onSelect={() => {}} edited_blocks={new Set()} onNeed={onNeed}/>);
    await act(async () => {});
    // 60 + 12 for one input, 3 × 60 + 12 and the scrollbar for the outputs
    expect(onNeed).toHaveBeenLastCalledWith(72 + 203);
    const table = screen.getByRole('table', { name: 'Blocks' });
    expect(parseFloat(table.style.getPropertyValue('--in-part'))).toBeCloseTo(100 * 72 / 275);
  });

  it('gives a long name a line of its own, without wider columns', async () => {
    const outputs = ['rgb', 'temporal_noise_motion_vectors', 'luma'].map(name => ({ name }));
    render(<BlockList blocks={[{ id: 'a', path: ['a'], name: 'a', enabled: true, inputs: [], outputs }]} has_streams selected={-1} onSelect={() => {}} edited_blocks={new Set()}/>);
    await act(async () => {});
    expect(screen.getByRole('table', { name: 'Blocks' }).style.getPropertyValue('--out')).toBe('60px');
    expect(button('temporal_noise_motion_vectors')).toHaveAttribute('data-long');
    expect(button('luma')).not.toHaveAttribute('data-long');
  });

  it('keeps one column when all the names are long', () => {
    expect(column_of({ a: 60, b: 150 })).toEqual({ column: 60, longest: 150 });
    expect(column_of({ a: 130, b: 500 })).toEqual({ column: 500, longest: 500 });
    expect(column_of({})).toEqual({ column: 0, longest: 0 });
  });

  it('has thin rows with the streams that fit, and says how many more', async () => {
    const names = count => Array.from({ length: count }, (_, i) => ({ name: `s${i}` }));
    const onSelect = vi.fn();
    // a line of 400px, 60 for each
    render(<BlockList blocks={[{ id: 'a', path: ['a'], name: 'a', enabled: true, inputs: names(2), outputs: names(10) }]} has_streams is_thin selected={-1} onSelect={onSelect} edited_blocks={new Set()}/>);
    await act(async () => {});
    expect(document.querySelectorAll('tbody [data-side="outputs"] .qa-sim-stream')).toHaveLength(7);
    fireEvent.click(button('4 more: s6, s7, s8, s9'));
    expect(onSelect).toHaveBeenCalledWith(0);
    expect(thin_row(400, 60, 6)).toEqual({ shown: 6, has_more: false });
    expect(thin_row(50, 60, 6)).toEqual({ shown: 1, has_more: true });
  });

  it('cuts names in their middle: their end tells them apart', () => {
    const measure = text => text.length;
    expect(cut_middle('luma', 4, measure)).toBe('luma');
    expect(cut_middle('chroma_subsampled_level_1', 16, measure)).toBe('chroma_s…level_1');
    expect(cut_middle('chroma_u', 7, measure)).toBe('chro…_u');
    // with little room, both ends give way
    expect(cut_middle('chroma_subsampled_level_1', 7, measure)).toBe('chr…l_1');
    expect(cut_middle('rgb', 1, measure)).toBe('r…b');
  });
});
