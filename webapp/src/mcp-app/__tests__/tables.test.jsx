/**
 * What the app's tables, lists of files and charts compute. Run with: cd webapp && npm test -- mcp-app
 */
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { DataTable } from '../DataTable';
import { FileBrowser } from '../FileBrowser';
import { byFolder, firstFile, kindOf, matching } from '../files';
import { ago, changeOf, duration, known, labelName, number, sha } from '../format';
import { linePath, logTicks, nearest, scale, spread, tick, ticks } from '../scale';
import { asTSV, rowFilter, sortRows } from '../table';

const columns = [
  { key: 'input', name: 'Input', value: r => r.input },
  { key: 'psnr', name: 'PSNR', numeric: true, highFirst: true, value: r => r.psnr },
  { key: 'denoise', name: 'denoise', value: r => r.denoise },
];
const rows = [
  { input: 'night/10', psnr: 28, denoise: 2 }, { input: 'night/2', psnr: null, denoise: 0.5 }, { input: 'day/1', psnr: 35.5, denoise: 'auto' },
];
const inputs = found => found.map(r => r.input);

describe('table', () => {
  it('filters by words and conditions', () => {
    const kept = query => inputs(rows.filter(rowFilter(query, columns)));
    expect(kept('night')).toEqual(['night/10', 'night/2']);
    expect(kept('-night')).toEqual(['day/1']);
    expect(kept('psnr>30')).toEqual(['day/1']);
    // without a value, no condition holds
    expect(kept('psnr<30')).toEqual(['night/10']);
    expect(kept('denoise=2 night')).toEqual(['night/10']);
    expect(kept('denoise=AUTO')).toEqual(['day/1']);
    // not one of our columns: a word
    expect(kept('scene=1')).toEqual([]);
    expect(kept('  ')).toHaveLength(3);
  });

  it('sorts names like people do, and what has no value last', () => {
    expect(inputs(sortRows(rows, columns[0], false))).toEqual(['day/1', 'night/2', 'night/10']);
    expect(inputs(sortRows(rows, columns[1], false))).toEqual(['night/10', 'day/1', 'night/2']);
    expect(inputs(sortRows(rows, columns[1], true))).toEqual(['day/1', 'night/10', 'night/2']);
    expect(sortRows(rows, undefined, true)).toBe(rows);
  });

  it('copies cells, never formulas', () => {
    expect(asTSV(columns, [{ input: '=HYPERLINK("http://x")', psnr: -3, denoise: '-1' }, { input: 'a\tb\nc' }]))
      .toBe('Input\tPSNR\tdenoise\n\'=HYPERLINK("http://x")\t-3\t-1\na b c\t\t');
  });
});

describe('DataTable', () => {
  const table = props => <DataTable id="t" columns={columns} rows={rows} rowKey={r => r.input} unit="run" {...props}/>;
  const shown = () => screen.getAllByRole('row').slice(1).map(row => row.cells[0].textContent);

  it('sorts by a click, filters, and opens a row with those shown', () => {
    const onOpen = vi.fn();
    render(table({ onOpen }));
    expect(shown()).toEqual(['night/10', 'night/2', 'day/1']);
    fireEvent.click(screen.getByRole('button', { name: /PSNR/ }));
    expect(shown()).toEqual(['day/1', 'night/10', 'night/2']);
    expect(screen.getByRole('columnheader', { name: /PSNR/ })).toHaveAttribute('aria-sort', 'descending');
    fireEvent.click(screen.getByRole('button', { name: /PSNR/ }));
    expect(shown()).toEqual(['night/10', 'day/1', 'night/2']);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'night' } });
    expect(screen.getAllByRole('status')[0]).toHaveTextContent('2 of 3 runs');
    fireEvent.click(screen.getByText('night/2'));
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(rows[1], [rows[0], rows[1]]);
    // with the keyboard
    const [first, second] = screen.getAllByRole('row').slice(1);
    first.focus();
    fireEvent.keyDown(first, { key: 'ArrowDown' });
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: 'Enter' });
    expect(onOpen).toHaveBeenCalledTimes(2);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nothing' } });
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(shown()).toHaveLength(3);
  });

  it('draws a part of thousands of rows', () => {
    const many = Array.from({ length: 5000 }, (_, i) => ({ input: `input ${i}`, psnr: i }));
    render(table({ rows: many }));
    expect(screen.getAllByRole('status')[0]).toHaveTextContent('5,000 runs');
    expect(screen.getAllByRole('row').length).toBeLessThan(100);
  });
});

describe('files', () => {
  const files = [
    { path: 'run.json', type: 'text', change: 'changed' }, { path: 'debug/10.png', type: 'image', change: 'identical' }, { path: 'debug/2.png', type: 'image', change: 'changed' },
    { path: 'gone.png', type: 'image', change: 'only in the reference' }, { path: 'voice.wav', type: 'binary' }, { path: 'zz.txt', type: 'text', declared: 'Report' },
  ];
  it('are known by their type, else their name', () => {
    expect(files.map(kindOf)).toEqual(['text', 'image', 'image', 'image', 'audio', 'text']);
    expect(kindOf({ path: 'a.csv', type: 'text' })).toBe('table');
    expect(kindOf({ path: 'a.bin' })).toBe('');
  });
  it('are by folder, those the project shows first', () => {
    expect(byFolder(files).map(({ folder, files: of }) => [folder, of.map(f => f.path)])).toEqual([
      ['', ['zz.txt', 'gone.png', 'run.json', 'voice.wav']], ['debug', ['debug/2.png', 'debug/10.png']]]);
    expect(matching(files, { query: 'debug 2' }).map(f => f.path)).toEqual(['debug/2.png']);
    expect(matching(files, { query: 'audio' }).map(f => f.path)).toEqual(['voice.wav']);
    expect(matching(files, { only: 'changed' }).map(f => f.path)).toEqual(['run.json', 'debug/2.png', 'gone.png']);
  });
  it('open on what says most of the run', () => {
    expect(firstFile(files).path).toBe('zz.txt');
    expect(firstFile(files.slice(0, 5)).path).toBe('debug/2.png');
    expect(firstFile([files[0], files[3]])).toBeNull();
  });
  it('are listed, searched, walked, and leave the room', () => {
    const onOpen = vi.fn();
    render(<FileBrowser id="f" files={[...files, ...Array.from({ length: 600 }, (_, i) => ({ path: `many/${i}.txt` }))]} opened="run.json" onOpen={onOpen}>content</FileBrowser>);
    const list = within(screen.getByRole('navigation', { name: 'Files' }));
    expect(list.getByText(/206 more: search for them/)).toBeInTheDocument();
    expect(list.getByRole('button', { name: /gone\.png/ })).toBeDisabled();
    fireEvent.keyDown(list.getByRole('button', { name: /run\.json/ }), { key: 'ArrowDown' });
    expect(onOpen.mock.lastCall[0].path).toBe('voice.wav');
    fireEvent.click(list.getByRole('button', { name: /^debug/ }));
    expect(list.queryByText('2.png')).not.toBeInTheDocument();
    fireEvent.change(list.getByRole('searchbox'), { target: { value: 'debug' } });
    expect(list.getByText('2.png')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'List of files' }));
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.getByText('content')).toBeInTheDocument();
  });
});

describe('scales', () => {
  it('have round ticks', () => {
    expect(ticks(0, 100)).toEqual([0, 20, 40, 60, 80, 100]);
    expect(ticks(27.3, 31.6)).toEqual([28, 29, 30, 31]);
    expect(ticks(0.1, 0.35)).toEqual([0.1, 0.15, 0.2, 0.25, 0.3, 0.35]);
    expect(ticks(3, 3)).toEqual([3]);
    // short: they must fit beside the plot
    expect([0, 0.0008, 0.00002, 27.5, 9999, 12000, 3e6, 2e20].map(tick)).toEqual(['0', '0.0008', '2e-5', '27.5', '9999', '12k', '3M', '2e+20']);
    expect(logTicks(0.001, 1000)).toHaveLength(4);
  });
  it('go to pixels and back', () => {
    for (const log of [false, true]) {
      const x = scale([1, 100], [10, 210], log);
      expect([x(1), x(100)]).toEqual([10, 210]);
      expect(x.invert(x(42))).toBeCloseTo(42);
    }
    expect(scale([1, 100], [0, 2], true)(10)).toBeCloseTo(1);
    const [lo, hi] = spread(5, 5);
    expect(lo).toBeLessThan(5);
    expect(hi).toBeGreaterThan(5);
    expect(nearest([0, 10, 20], 13)).toBe(1);
  });
  it('break lines where there is no value, and keep the extremes of crowded pixels', () => {
    const same = v => v;
    expect(linePath([0, 1, 2, 3, 4], [1, 2, null, 4, 5], same, same)).toBe('M0.0,1.0L1.0,2.0M3.0,4.0L4.0,5.0');
    const xs = Array.from({ length: 10_000 }, (_, i) => i / 1000), ys = xs.map((_, i) => i === 5001 ? 99 : 1);
    const path = linePath(xs, ys, same, same);
    expect(path).toContain(',99.0');
    expect(path.length).toBeLessThan(1000);
  });
});

describe('what is written', () => {
  it('numbers', () => {
    expect(number(12345.6)).toBe('12,346');
    expect(number(42)).toBe('42.00');
    expect(number(42, ' tests', 1, true)).toBe('42 tests');
    expect(number(0.0498, '%', 100)).toBe('4.980%');
    expect(number(null)).toBe('–');
    expect(duration(903)).toBe('15m 03s');
  });
  it('changes, and which way they are', () => {
    expect(changeOf({ smaller_is_better: true }, 11, 10)).toMatchObject({ text: '+10.00%', verdict: 'worse' });
    expect(changeOf({ smaller_is_better: false }, 11, 10)).toMatchObject({ verdict: 'better' });
    expect(changeOf({}, 11, 10)).toMatchObject({ verdict: 'changed' });
    expect(changeOf({ smaller_is_better: true }, 11, 10, true)).toMatchObject({ verdict: 'same' });
    expect(changeOf({}, 11, null)).toBeNull();
  });
  it('names, and nothing for what git didn\'t say', () => {
    expect([known('main'), known('<NA>'), known('<local:alice>'), known(undefined)]).toEqual(['main', '', '', '']);
    expect([labelName('nightly'), labelName('@alice| default'), labelName('@alice| tuning')]).toEqual(['nightly', 'alice · local run', 'alice · tuning']);
    expect([sha('a1b2c3d400000000000000000000000000000000'), sha('<local:alice>')]).toEqual(['a1b2c3d4', '<local:alice>']);
    const now = Date.parse('2026-12-28T12:00:00Z');
    expect(ago('2026-12-27T10:00:00Z', now)).toBe('yesterday');
    expect(ago('not a date', now)).toBe('');
  });
});
