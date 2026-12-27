// What the reader gets from files written by scikit-rf (tests/fixtures/touchstone/make.py), and from the format's own examples
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { axis_style, plan_ports, signals_table } from '../table';
import { read_touchstone } from '../touchstone';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures');
const json_of = name => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8'));
const off = (values, expected, tolerance) => expected.flatMap((want, i) => Math.abs(values[i] - want) <= tolerance * Math.max(1, Math.abs(want)) ? [] : [`${i}: ${values[i]} instead of ${want}`]);

describe('Touchstone files', () => {
  const expected = json_of('touchstone/expected.json');
  it.each(Object.keys(expected))('reads %s like scikit-rf', name => {
    const { hz, ...parameters } = expected[name];
    const { x, signals } = read_touchstone(fs.readFileSync(path.join(folder, 'touchstone', name), 'utf8'), name);
    expect(off(x.values, hz, 1e-9)).toEqual([]);
    expect(signals.map(signal => signal.name).sort()).toEqual(Object.keys(parameters).sort());
    // the files have 6 digits
    const wrong = signals.flatMap(({ name: signal, re, im }) => [
      ...off(re, parameters[signal].map(v => v[0]), 1e-5), ...off(im, parameters[signal].map(v => v[1]), 1e-5),
    ].map(value => `${signal} ${value}`));
    expect(wrong).toEqual([]);
  });

  const values = (network, name) => { const { re, im } = network.signals.find(signal => signal.name === name); return Array.from(re, (v, r) => [v, im[r]]); };

  it('follows the defaults, comments, and stops before the noise parameters', () => {
    const network = read_touchstone('! an amplifier\n#\n1 1 0 2 0 3 0 4 0 ! first\n2 1 0 2 0 3 0 4 0\n! noise\n1 2 .5 60 .3\n2 2.5 .5 60 .3\n', 'a.S2P');
    // GHz, magnitude and angle; S21 comes before S12
    expect(Array.from(network.x.values)).toEqual([1e9, 2e9]);
    expect(network.signals.map(({ name, re }) => [name, re[0]])).toEqual([['S11', 1], ['S21', 2], ['S12', 3], ['S22', 4]]);
  });

  it('reads version 2: the ports, the order and half matrices', () => {
    const v2 = ({ ports, more = '', data }) => read_touchstone(`[Version] 2.0\n# Hz S RI R 50\n[Number of Ports] ${ports}\n${more}[Reference] 50\n75 75\n[Network Data]\n${data}\n[Noise Data]\n1 2 3 4 5\n[End]\n`, 'any.ts');
    const ordered = v2({ ports: 2, more: '[Two-Port Data Order] 12_21\n', data: '5 1 0 2 0 3 0 4 0' });
    expect([values(ordered, 'S12'), values(ordered, 'S21')]).toEqual([[[2, 0]], [[3, 0]]]);
    const lower = v2({ ports: 3, more: '[Matrix Format] Lower\n', data: '5 11 0\n21 0 22 0\n31 0 32 0 33 0' });
    expect([values(lower, 'S31'), values(lower, 'S13'), values(lower, 'S22')]).toEqual([[[31, 0]], [[31, 0]], [[22, 0]]]);
  });

  it("says what's wrong", () => {
    expect(() => read_touchstone('# Hz S RI R 50\n1 2 3', 'data.txt')).toThrow(/how many ports/);
    expect(() => read_touchstone('! nothing', 'a.s1p')).toThrow(/no data/);
    expect(() => read_touchstone('some text', 'a.s1p')).toThrow(/not numbers/);
    expect(() => read_touchstone('1 2 3', 'a.s2p')).toThrow(/2 ports have 9 for each frequency/);
  });

  it('draws the ports a signal goes in apart, from 3 ports', () => {
    const plots = name => {
      const network = read_touchstone(fs.readFileSync(path.join(folder, 'touchstone', name), 'utf8'), name);
      return plan_ports(network, 'dB', network.signals.map(signal => signal.name)).map(({ title, names }) => [title, names]);
    };
    expect(plots('filter.s2p')).toEqual([[undefined, ['S11', 'S21', 'S12', 'S22']]]);
    expect(plots('divider.s3p')).toEqual([['From port 1', ['S11', 'S21', 'S31']], ['From port 2', ['S12', 'S22', 'S32']], ['From port 3', ['S13', 'S23', 'S33']]]);
  });
});

describe('signals as tables', () => {
  const complex = { name: 'V(out)', unit: 'V', in_db: true, re: Float64Array.from([1, 0, 0]), im: Float64Array.from([0, -0.1, 0]) };
  const frequency = { name: 'frequency', unit: 'Hz', values: Float64Array.from([1, 10, 100]) };

  it('gives the magnitude in dB, or the phase in degrees', () => {
    const [x, magnitude] = signals_table({ x: frequency, signals: [complex] }, 'magnitude').columns;
    expect(x.name).toBe('frequency (Hz)');
    expect([magnitude.unit, magnitude.values[0], magnitude.values[2]]).toEqual(['dB', 0, -Infinity]);
    expect(magnitude.values[1]).toBeCloseTo(-20, 9);
    const [, phase] = signals_table({ x: frequency, signals: [complex] }, 'phase').columns;
    expect([phase.unit, phase.values[1]]).toEqual(['degrees', -90]);
  });

  it('leaves a gap between the steps of a simulation', () => {
    const steps = Float64Array.from({ length: 60 }, (_, i) => i % 20);
    const table = signals_table({ x: { name: 'time', unit: 's', values: steps }, signals: [{ name: 'V(out)', unit: 'V', re: steps }] });
    expect(table.length).toBe(62);
    expect(Array.from(table.columns[1].values).flatMap((v, r) => Number.isNaN(v) ? [r] : [])).toEqual([20, 41]);
  });

  it('draws frequencies in decades on a log axis', () => {
    const style = values => axis_style({ unit: 'Hz', values: Float64Array.from(values) }).type;
    expect(style([10, 100, 1000, 10000])).toBe('log');
    expect(style([1e9, 2e9, 3e9, 4e9])).toBeUndefined();
    expect(style([0, 10, 100])).toBeUndefined();
    expect(axis_style({ unit: 's', values: Float64Array.from([1, 10, 100, 1000]) }).type).toBeUndefined();
  });
});
