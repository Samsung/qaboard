import { describe, expect, it } from 'vitest';
import { plot_yaml, is_plot } from '../choice';
import { comparison_plan } from '../compare';
import { gallery } from '../gallery';

const plan = (name, options, count = 2) => comparison_plan(Array.from({ length: count }, (_, r) => gallery[name](r)), options);

describe('overlay or side by side', () => {
  it.each(['one curve', 'subplots, moved in the reference', 'grouped bars', 'stacked bars', 'boxes', 'radar', '3D trajectory', 'numbers', 'table'])('%s: on the same axes by default', name => {
    expect(plan(name)).toMatchObject({ view: 'overlay', by_default: 'overlay', can_overlay: true });
  });

  it.each(['heatmap', 'pie'])('%s: side by side, whatever people or qaboard.yaml ask', name => {
    expect(plan(name, { side_by_side: false, choice: 'overlay' })).toMatchObject({ view: 'side-by-side', can_overlay: false, reason: expect.stringContaining('would hide each other') });
  });

  it('side by side when it would be hard to read, unless asked', () => {
    expect(plan('many curves')).toMatchObject({ view: 'side-by-side', can_overlay: true, reason: expect.stringContaining('more than 10 curves') });
    expect(plan('many curves', { side_by_side: false }).view).toBe('overlay');
    expect(plan('many curves', { choice: 'overlay' }).view).toBe('overlay');
    // a table's cells can only say what one reference had
    expect(plan('table', {}, 3).view).toBe('side-by-side');
  });

  it("side by side when the axes don't have the same type, or a subplot is missing", () => {
    const figure = (x, more) => ({ data: [{ x, y: [1, 2], ...more }], layout: {} });
    expect(comparison_plan([figure([1, 2]), figure(['a', 'b'])]).reason).toContain('type');
    expect(comparison_plan([figure([1, 2]), figure([1, 2], { xaxis: 'x2', yaxis: 'y2' })]).reason).toContain('subplots');
  });

  it("people's choice wins over qaboard.yaml", () => {
    expect(plan('one curve', { side_by_side: true })).toMatchObject({ view: 'side-by-side', reason: undefined });
    expect(plan('one curve', { side_by_side: true, choice: 'overlay' })).toMatchObject({ view: 'overlay', by_default: 'side-by-side' });
    expect(plan('one curve', { side_by_side: false, choice: 'side-by-side' }).view).toBe('side-by-side');
  });
});

describe('what to paste in qaboard.yaml', () => {
  const config = { outputs: { visualizations: [{ name: 'Loss', path: 'plots/:step.plotly.json' }] } };
  it("the visualization, with its path as it is there", () => {
    expect(plot_yaml({ config, name: 'Loss', path: 'plots/3.plotly.json', side_by_side: true })).toBe(
      'outputs:\n  visualizations:\n    - name: "Loss"\n      path: "plots/:step.plotly.json"\n      side_by_side: true\n'
    );
  });
  it('a file without a visualization', () => {
    expect(plot_yaml({ config, path: 'a.plotly.json', side_by_side: false })).toContain('    - path: "a.plotly.json"\n      side_by_side: false');
  });
  it('knows which visualizations are plots', () => {
    expect([{ path: 'a.plotly.json' }, { type: 'plotly/json', path: 'a.json' }, { path: 'a.plotly.html' }, { path: 'a.png' }, {}].map(is_plot)).toEqual([true, true, false, false, false]);
  });
});
