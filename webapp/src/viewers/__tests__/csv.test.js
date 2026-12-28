// Tables saved as text: how they're read, which ones open as curves, and how two are compared.
// The files in tests/fixtures/csv/ are small made-up ones, in the formats of real tools: a battery cycler's log, OpenFOAM's
// residuals, a chromatogram's peaks, GROMACS's energies
import fs from 'fs';
import path from 'path';
import { describe, expect, it } from 'vitest';

import { cell_text, column_index, read_table } from '../csv/parse';
import { MAX_POINTS, axis_column, curve_columns, curves_figure, opens_on, plan_plots, thin } from '../csv/curves';
import { ADDED, CHANGED, REMOVED, SAME, cell_changed, compare_tables, key_columns } from '../csv/compare';
import { comparison_plan } from '../plotly/compare';
import { merge_figures } from '../plotly/merge';
import { is_csv } from '../fileTypes';

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/csv', name), 'utf8');
const read = (name, options) => read_table(fixture(name), { path: name, ...options });
const columns = table => table.columns.map(({ name, kind }) => `${name}: ${kind}`);
const row = (table, r) => table.columns.map((_, c) => cell_text(table, r, c));

describe('CSV files', () => {
  it.each(['a.csv', 'out/B.CSV', 'peaks.tsv', 'energy.xvg'])('%s is one', name => expect(is_csv(name)).toBe(true));
  it.each(['a.csv.json', 'csv', 'a.dat', 'a.xls', '', undefined])("%s isn't", name => expect(is_csv(name)).toBe(false));
});

describe('reading tables', () => {
  it('a header, comments, a row of units', async () => {
    const table = await read('battery-new.csv');
    expect(columns(table)).toEqual(['time: number', 'voltage: number', 'current: number', 'temperature: number', 'soc: number', 'state: text']);
    expect(table.columns.map(column => column.unit)).toEqual(['s', 'V', 'A', 'degC', '%', undefined]);
    expect(table.length).toBe(240);
    expect(row(table, 0)[5]).toBe('charge');
  });

  it("OpenFOAM's: the header is a comment, tabs and spaces", async () => {
    const table = await read('residuals-new.dat');
    expect(columns(table)).toEqual(['Time: number', 'Ux: number', 'Uy: number', 'p: number']);
    expect(table.length).toBe(300);
  });

  it("GROMACS's: names in commands, aligned with spaces", async () => {
    const table = await read('energy.xvg');
    expect(columns(table)).toEqual(['Time (ps): number', 'Potential: number', 'Temperature: number']);
    expect(table.columns[0].unit).toBe('ps');
    expect(table.length).toBe(40);
  });

  it('quoted cells, with separators, quotes and new lines', async () => {
    const table = await read_table('name,note,n\r\n"Smith, J","said ""hi""\nand left",1\r\nplain,5" pipe,2\r\n');
    expect(row(table, 0)).toEqual(['Smith, J', 'said "hi"\nand left', '1']);
    expect(row(table, 1)).toEqual(['plain', '5" pipe', '2']);
  });

  it('other separators, and decimal commas', async () => {
    const table = await read_table('sep=;\nt;v\n0;1,5\n1;2,25\n');
    expect([...table.columns[1].values]).toEqual([1.5, 2.25]);
    expect(row(table, 1)).toEqual(['1', '2,25']);
    expect(columns(await read_table('a|b\nx|2\n'))).toEqual(['a: text', 'b: number']);
    expect(columns(await read_table('a, b\tc\n1, 2\t3\n', { path: 'x.tsv' }))).toEqual(['a, b: text', 'c: number']);
  });

  it('decimal commas on every line, as many as there are separators', async () => {
    for (const separator of [';', '\t']) {
      const lines = ['part;temp;pressure', ...Array.from({ length: 12 }, (_, i) => `M${i};2${i % 10},67;1,84${i % 10}`)];
      const table = await read_table(lines.join('\n').replaceAll(';', separator));
      expect(columns(table)).toEqual(['part: text', 'temp: number', 'pressure: number']);
      expect(table.columns[1].values[1]).toBe(21.67);
    }
  });

  it('keeps what the file says: zeros, precision, missing values', async () => {
    const table = await read_table('id,x\n007,6.10\n008,NaN\n009,\n010,-inf\n');
    expect(row(table, 0)).toEqual(['007', '6.10']);
    expect(row(table, 1)).toEqual(['008', 'NaN']);
    expect(row(table, 2)).toEqual(['009', '']);
    expect([...table.columns[1].values]).toEqual([6.1, NaN, NaN, -Infinity]);
  });

  it('a text far in a column of numbers makes it texts, with the first ones as written', async () => {
    const table = await read_table('a,b\n1.50,1\n2,2\nbroken,3\n');
    expect(table.columns[0].values).toEqual(['1.50', '2', 'broken']);
  });

  it('without a header, with a title before it, with names of rows without a name', async () => {
    expect(columns(await read_table('1,2\n3,4\n'))).toEqual(['Column 1: number', 'Column 2: number']);
    const titled = await read_table('Run 12\nOperator: X\n\na,b,c\n1,2,3\n4,5,6\n7,8,9\n');
    expect(columns(titled)).toEqual(['a: number', 'b: number', 'c: number']);
    expect(titled.before).toBe(2);
    expect(columns(await read_table('mean sd n\nr1 1 2 3\nr2 4 5 6\n'))).toEqual(['Column 1: text', 'mean: number', 'sd: number', 'n: number']);
  });

  it('two lines', async () => {
    const table = await read_table('name,score\ncat,0.9\n');
    expect([columns(table), table.length]).toEqual([['name: text', 'score: number'], 1]);
    expect(opens_on(table)).toBe('table');
  });

  it("the last line of a file read in part is left out", async () => {
    expect((await read_table('a,b\n1,2\n3,4\n5', { partial: true })).length).toBe(2);
  });

  it("says why a file isn't a table", async () => {
    await expect(read_table('')).rejects.toThrow('it is empty');
    await expect(read_table('a,b\n')).rejects.toThrow('it has no rows');
    await expect(read_table('Done in 3 s\nall good\nbye\n')).rejects.toThrow('no columns');
    await expect(read_table('one, two\nthree\nfour, five, six\nseven\neight\nnine, ten\n')).rejects.toThrow('columns');
    await expect(read_table('a\0b,c\n')).rejects.toThrow('binary');
  });

  it('gives the page time to draw while it reads a big file', async () => {
    const text = `t,v\n${Array.from({ length: 300_000 }, (_, i) => `${i},${i % 7}`).join('\n')}\n`;
    let ticks = 0;
    const timer = setInterval(() => ticks++, 1);
    const table = await read_table(text);
    clearInterval(timer);
    expect(table.length).toBe(300_000);
    expect(cell_text(table, 299_999, 0)).toBe('299999');
    expect(ticks).toBeGreaterThan(0);
    const controller = new AbortController();
    const reading = read_table(text, { signal: controller.signal });
    controller.abort();
    await expect(reading).rejects.toThrow('aborted');
  });
});

describe('what a table opens on', () => {
  it.each(['battery-new.csv', 'residuals-new.dat', 'energy.xvg'])('%s: curves', async name => expect(opens_on(await read(name))).toBe('curves'));
  it('a list of peaks: a table, even when they are numbered', async () => {
    expect(opens_on(await read('peaks-new.csv'))).toBe('table');
    const numbered = await read_table(`peak,rt,area\n${Array.from({ length: 80 }, (_, i) => `${i + 1},${i * 0.2},${(i * 37) % 100}`).join('\n')}`);
    expect(opens_on(numbered)).toBe('table');
    expect(opens_on(numbered, { x: 'rt' })).toBe('curves');
  });
  it('key: a table', async () => expect(opens_on(await read('battery-new.csv'), { row_key: 'time' })).toBe('table'));
  it('the axis: named by people without its unit, or the row number', async () => {
    const table = await read('energy.xvg');
    expect(column_index(table, 'time')).toBe(0);
    expect(axis_column(table, 'temperature')).toBe(2);
    expect(axis_column(table, 'row')).toBe(-1);
    expect(curve_columns(table, undefined, ['temperature', 'nope'])).toEqual(['Temperature']);
  });
});

describe('curves', () => {
  it('columns that would be flat on the same axes have their own', async () => {
    const table = await read('battery-new.csv');
    const plots = plan_plots([table], curve_columns(table));
    expect(plots.map(plot => plot.names)).toEqual([['voltage'], ['current'], ['temperature'], ['soc']]);
  });

  it("residuals share a log axis, unless a reference's reach 0", async () => {
    const table = await read('residuals-new.dat');
    const names = curve_columns(table);
    expect(plan_plots([table], names)).toMatchObject([{ names: ['Ux', 'Uy', 'p'], log: true }]);
    const zeros = await read_table('Time,Ux,Uy,p\n1,1,1,1\n2,0,0,0\n3,0,0,0\n');
    expect(plan_plots([table, zeros], names).every(plot => !plot.log)).toBe(true);
  });

  it('are drawn on the same axes as the reference', async () => {
    const tables = [await read('battery-new.csv'), await read('battery-ref.csv')];
    const plots = plan_plots(tables, curve_columns(tables[0]));
    const figures = tables.map(table => curves_figure(table, plots, { width: 840 }));
    expect(comparison_plan(figures)).toMatchObject({ view: 'overlay', can_overlay: true });
    const { data, sides, missing } = merge_figures(figures.map((figure, i) => ({ id: `${i}`, label: `v${i}`, color: '#2d72d2', figure })));
    expect(missing).toEqual([]);
    // the current is the same until the discharge: still 4 curves for each
    expect(data).toHaveLength(8);
    expect(sides[1].dash).toBe('dash');
  });

  it("texts from the file aren't HTML", async () => {
    const table = await read_table('t,a<b>x</b>\n0,1\n1,2\n2,3\n');
    const { data, layout } = curves_figure(table, plan_plots([table], curve_columns(table)), { width: 840 });
    expect(JSON.stringify([data[0].name, layout.annotations[0].text])).not.toContain('<b>');
  });

  it('keep the spikes when they are thinned', () => {
    const y = new Float64Array(1_000_000).fill(1);
    y[654_321] = 99;
    y.fill(NaN, 0, 5000);
    const x = Float64Array.from(y, (_, i) => i);
    const thinned = thin(x, y);
    expect(thinned.y.length).toBeLessThanOrEqual(MAX_POINTS);
    expect(thinned.x[thinned.y.indexOf(99)]).toBe(654_321);
    expect(thinned.y[0]).toBe(null);
  });
});

describe('tables compared', () => {
  const statuses = ({ status }) => [...status];

  it('by their key: a peak that moves is the same peak', async () => {
    const [table, ref] = [await read('peaks-new.csv'), await read('peaks-ref.csv')];
    const keys = key_columns(table, ref);
    expect(keys).toEqual(['peak']);
    const comparison = await compare_tables(table, ref, { keys });
    expect(statuses(comparison)).toEqual([CHANGED, CHANGED, CHANGED, CHANGED, REMOVED, CHANGED, ADDED]);
    // the one that was lost is where it was
    expect([comparison.rows[4], cell_text(ref, comparison.ref_rows[4], 0)]).toEqual([-1, 'impurity A']);
  });

  it('within a tolerance per column', async () => {
    const [table, ref] = [await read('peaks-new.csv'), await read('peaks-ref.csv')];
    const comparison = await compare_tables(table, ref, { keys: ['peak'], tolerance: { rt_min: 0.01, area: '0.1%', height: '1%', snr: 1 } });
    expect(statuses(comparison)).toEqual([SAME, SAME, CHANGED, SAME, REMOVED, SAME, ADDED]);
    expect(table.columns.map((_, c) => cell_changed(comparison, 2, 2, c))).toEqual([false, false, true, true, true]);
    // one for all the columns; what isn't a tolerance is none
    expect((await compare_tables(table, ref, { keys: ['peak'], tolerance: '50%' })).counts).toEqual([5, 0, 1, 1]);
    expect((await compare_tables(table, ref, { keys: ['peak'], tolerance: 'a bit' })).counts[CHANGED]).toBe(5);
  });

  it('by several columns, whatever the order of the rows', async () => {
    const table = await read_table('frame,object,score\n1,a,0.5\n1,b,0.6\n2,a,0.70\n');
    const ref = await read_table('frame,object,score\n2,a,0.7\n1,b,0.6\n1,a,0.4\n');
    expect(key_columns(table, ref)).toEqual([]);
    const keys = key_columns(table, ref, ['frame', 'object']);
    expect(statuses(await compare_tables(table, ref, { keys }))).toEqual([CHANGED, SAME, SAME]);
  });

  it('by their position without a key, and the same key twice in order', async () => {
    const [table, ref] = [await read_table('k,v\na,1\na,2\na,3\n'), await read_table('k,v\na,1\na,9\n')];
    expect(statuses(await compare_tables(table, ref, { keys: key_columns(table, ref) }))).toEqual([SAME, CHANGED, ADDED]);
    expect(statuses(await compare_tables(table, ref, { keys: ['k'] }))).toEqual([SAME, CHANGED, ADDED]);
  });

  it("columns that only one has don't make every row different", async () => {
    const comparison = await compare_tables(await read_table('id,a,b\n1,2,3\n'), await read_table('id,a,c\n1,2.0,3\n'), { keys: ['id'] });
    expect(comparison).toMatchObject({ counts: [1, 0, 0, 0], only_new: ['b'], only_ref: ['c'] });
  });

  it('missing values: the same when both are', async () => {
    const [table, ref] = [await read_table('id,a\nx,NaN\ny,1\nz,\n'), await read_table('id,a\nx,\ny,NaN\nz,2\n')];
    expect(statuses(await compare_tables(table, ref, { keys: ['id'] }))).toEqual([SAME, CHANGED, CHANGED]);
  });
});
