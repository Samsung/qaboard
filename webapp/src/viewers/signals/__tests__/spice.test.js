// What the reader gets from files written by ngspice, and by spicelib like LTspice's (tests/fixtures/spice/make.py)
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { is_spice, read_spice } from '../spice';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures');
const bytes_of = name => new Uint8Array(fs.readFileSync(path.join(folder, name)));
const json_of = name => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8'));
const off = (values, expected, tolerance) => expected.flatMap((want, i) => Math.abs(values[i] - want) <= tolerance * Math.max(1, Math.abs(want)) ? [] : [`${i}: ${values[i]} instead of ${want}`]);

describe('SPICE raw files', () => {
  const expected = json_of('spice/expected.json');
  it.each(Object.keys(expected))('reads %s like spicelib', name => {
    const plots = read_spice(bytes_of(`spice/${name}`));
    expect(plots).toHaveLength(expected[name].length);
    plots.forEach((plot, p) => {
      const columns = Object.fromEntries([[plot.x.name, { re: plot.x.values }], ...plot.signals.map(signal => [signal.name, signal])]);
      expect(Object.keys(columns).sort()).toEqual(Object.keys(expected[name][p]).sort());
      const wrong = Object.entries(expected[name][p]).flatMap(([signal, want]) => [
        ...off(columns[signal].re, want.map(v => Array.isArray(v) ? v[0] : v), 1e-12),
        ...(signal !== plot.x.name && Array.isArray(want[0]) ? off(columns[signal].im, want.map(v => v[1]), 1e-12) : []),
      ].map(value => `${signal} ${value}`));
      expect(wrong).toEqual([]);
    });
  });

  it('says what the signals are', () => {
    const [plot] = read_spice(bytes_of('spice/ngspice.tran.raw'));
    expect([plot.name, plot.is_complex, plot.truncated, plot.x.unit]).toEqual(['Transient Analysis', false, false, 's']);
    expect(plot.signals.map(({ name, unit }) => [name, unit])).toEqual([['v(in)', 'V'], ['v(out)', 'V'], ['i(v1)', 'A']]);
  });

  it('knows them from the images of cameras', () => {
    expect(is_spice(bytes_of('spice/ngspice.ac.raw'))).toBe(true);
    expect(is_spice(bytes_of('spice/ltspice.ac.raw'))).toBe(true);
    expect(is_spice(new Uint8Array([64, 0, 65, 0, 66, 0, 64, 0, 60, 0, 61, 0, 62, 0]))).toBe(false);
    expect(is_spice(new Uint8Array(0))).toBe(false);
    expect(() => read_spice(new Uint8Array(100))).toThrow(/doesn't start like/);
  });

  it('reads what a killed simulation wrote', () => {
    const bytes = bytes_of('spice/ngspice.tran.raw');
    const [plot] = read_spice(bytes.subarray(0, bytes.length - 100));
    expect([plot.length, plot.truncated]).toEqual([96, true]);
    // ngspice writes the number of points at the end
    const text = Array.from(bytes, byte => String.fromCharCode(byte)).join('').replace(/No\. Points: \d+ */, 'No. Points: 0');
    expect(read_spice(Uint8Array.from(text, character => character.charCodeAt(0)))[0].length).toBe(100);
  });
});
