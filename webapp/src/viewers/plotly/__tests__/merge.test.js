import { describe, expect, it } from 'vitest';
import { gallery } from '../gallery';
import { merge_figures } from '../merge';
import { type_of } from '../figure';

const colors = ['#2d72d2', '#9752fe', '#cf0494'];
const labels = ['ISP v2', 'v1.4', 'v1.3'];
const sides_of = (figure, count = 2) => labels.slice(0, count).map((label, r) => ({ id: r === 0 ? 'new' : `reference ${r}`, label, color: colors[r], figure: figure(r) }));
const merge = (name, count, options) => merge_figures(sides_of(gallery[name], count), options);
const of_side = ({ data }, r) => data.filter(trace => trace.uid?.startsWith(r === 0 ? 'new-' : `reference-${r}-`));
const curve = (name, line, more) => ({ type: 'scatter', mode: 'lines', name, x: [1, 2], y: [3, 4], line, ...more });

describe('the room above the axes', () => {
  const top_of = layout => merge_figures([{ id: 'new', label: 'new', color: colors[0], figure: { data: [curve('a', {})], layout } }], { alone: true }).layout.margin?.t;
  it('is small without a title, else the figure\'s or Plotly\'s', () => {
    expect(top_of({})).toBe(40);
    expect(top_of({ title: { text: '' }, margin: { l: 10 } })).toBe(40);
    expect(top_of({ title: { text: 'Loss' } })).toBe(undefined);
    expect(top_of({ title: 'Loss' })).toBe(undefined);
    expect(top_of({ margin: { t: 5 } })).toBe(5);
    expect(top_of({ template: { layout: { margin: { t: 60 } } } })).toBe(undefined);
    // the titles of subplots fit, not a note above them
    expect(top_of({ annotations: [{ text: 'left', yref: 'paper', y: 1 }] })).toBe(40);
    expect(top_of({ annotations: [{ text: 'a note', yref: 'paper', y: 1.15 }] })).toBe(undefined);
  });
});

describe('curves on the same axes', () => {
  it("a single curve takes the results' colors, the references' dashed, a dash each", () => {
    const merged = merge('one curve', 3);
    const lines = [0, 1, 2].map(r => of_side(merged, r)[0].line);
    expect(lines[0]).toEqual({ color: '#2d72d2' });
    expect(lines[1].dash).toBe('dash');
    expect(lines[2].dash).toBe('dot');
    expect(new Set(lines.map(line => line.color)).size).toBe(3);
    // the new run's is drawn last: over the others
    expect(merged.data.at(-1).uid).toBe('new-0');
    // the page says whose the curves are, above the plot
    expect(merged.layout.showlegend).toBe(false);
    expect(merged.sides.map(side => side.color)).toEqual(lines.map(line => line.color));
  });

  it('several curves keep their colors, washed out for the reference, and one legend entry each', () => {
    const merged = merge_figures(sides_of(r => ({ data: ['train', 'test'].map((name, k) => curve(name, { color: ['#c87619', '#238551'][k] }, { y: [r, k] })), layout: {} })));
    const [new_, ref] = [of_side(merged, 0), of_side(merged, 1)];
    expect(new_.map(trace => trace.line.color)).toEqual(['#c87619', '#238551']);
    expect(ref.every((trace, i) => trace.line.dash === 'dash' && trace.line.color !== new_[i].line.color)).toBe(true);
    expect(ref.every(trace => trace.showlegend === false)).toBe(true);
    // a click on the legend hides both
    expect(ref.map(trace => trace.legendgroup)).toEqual(new_.map(trace => trace.legendgroup));
    expect(ref.map(trace => trace.name)).toEqual(['v1.4 · train', 'v1.4 · test']);
  });

  it("matches curves whose names say their results, and doesn't draw the same curve twice", () => {
    const merged = merge('curves with colors, dynamic names, the same SLO');
    expect(of_side(merged, 1).map(trace => trace.name)).toEqual(['v1.4 · person (AP 0.60)', 'v1.4 · dog (AP 0.40)']);
    expect(merged.sides[1].same).toEqual(['car (AP 0.60)', 'SLO']);
    // the SLO is dotted: the references aren't
    expect(merge('curves with colors, dynamic names, the same SLO', 3).sides.map(side => side.dash)).toEqual(['solid', 'dash', 'dashdot']);
  });

  it('a curve only the reference has gets a color of its own', () => {
    const merged = merge('curves without colors, one more in the reference');
    const new_colors = of_side(merged, 0).map(trace => trace.line.color);
    expect(new_colors).toEqual(['#1f77b4', '#ff7f0e']);
    const warmup = of_side(merged, 1).find(trace => trace.name === 'v1.4 · warmup');
    expect(warmup.showlegend).toBeUndefined();
    expect(new_colors).not.toContain(warmup.line.color);
  });

  it("another dash when the reference's would look like one of the new run's curves", () => {
    const merged = merge_figures(sides_of(r => ({ data: [curve('measured', { color: '#222222' }, { y: [r, 1] }), curve('target', { color: '#888888', dash: 'dash' }, { y: [r, 2] })], layout: {} })));
    expect(of_side(merged, 1)[0].line.dash).not.toBe('dash');
  });

  it("draws the reference's subplots where the new run has them", () => {
    const merged = merge('subplots, moved in the reference');
    const new_ = of_side(merged, 0), ref = of_side(merged, 1);
    expect(new_).toHaveLength(4);
    // Loss, Accuracy, Learning rate: first, second and fourth in the new figure
    expect(ref.map(trace => trace.xaxis ?? 'x').toSorted()).toEqual(['x', 'x2', 'x4']);
    expect(ref.find(trace => trace.xaxis === 'x4').y).toEqual(gallery['subplots, moved in the reference'](1).data[0].y);
  });

  it("tells points apart by their markers, whatever symbol Plotly Express writes", () => {
    const merged = merge('Plotly Express facets', 3);
    expect(of_side(merged, 0)[0].marker.symbol).toBe('circle');
    expect(of_side(merged, 1)[0].marker.symbol).toBe('circle-open');
    expect(of_side(merged, 2)[0].marker.symbol).toBe('diamond-open');
    // the hover label says whose it is
    expect(of_side(merged, 1)[0].hovertemplate).toContain('<extra>v1.4 · A</extra>');
  });

  it("outlines the references' areas, in stacks of their own", () => {
    const merged = merge('stacked areas');
    const ref = of_side(merged, 1);
    expect(new Set(ref.map(trace => trace.stackgroup))).toEqual(new Set(['one reference 1']));
    expect(ref.every(trace => trace.fillcolor === 'rgba(0,0,0,0)')).toBe(true);
    // over the new run's areas
    expect(merged.data.at(-1).uid).toMatch(/^reference-1/);
  });

  it("shows the reference's shapes that moved", () => {
    const { shapes } = merge('one curve with its color').layout;
    expect(shapes.map(shape => [shape.x0, shape.line.dash])).toEqual([[20, undefined], [29, 'dash']]);
  });
});

describe('bars, boxes and the rest', () => {
  it('stacks are next to each other, the reference hatched', () => {
    const merged = merge('stacked bars');
    const groups = r => new Set(of_side(merged, r).map(trace => trace.offsetgroup));
    expect(groups(0).size).toBe(1);
    expect(groups(1).size).toBe(1);
    expect(groups(0)).not.toEqual(groups(1));
    expect(of_side(merged, 1).every(trace => trace.marker.pattern.shape === '/')).toBe(true);
    expect(of_side(merged, 0).every(trace => trace.marker.pattern === undefined)).toBe(true);
  });

  it('grouped bars: each is next to its reference, categories in the order of the new run', () => {
    const merged = merge('grouped bars');
    expect(merged.data.map(trace => trace.uid)).toEqual(['new-0', 'reference-1-0', 'new-1', 'reference-1-1']);
    expect(new Set(merged.data.map(trace => trace.offsetgroup)).size).toBe(4);
    expect(merged.layout.xaxis.categoryarray).toEqual(['read', 'write', 'scan', 'new', 'old']);
  });

  it('keeps a color per bar', () => {
    const [ref] = of_side(merge('a color per bar'), 1);
    expect(new Set(ref.marker.color).size).toBe(4);
  });

  it('outlines histograms, with the same bins', () => {
    const merged = merge('histogram of samples');
    const [new_] = of_side(merged, 0), [ref] = of_side(merged, 1);
    expect(new_).toMatchObject({ type: 'histogram', autobinx: false, xbins: { size: 0.5 } });
    expect(ref).toMatchObject({ type: 'scatter', mode: 'lines', line: { shape: 'hvh', dash: 'dash' } });
    expect(ref.x[1] - ref.x[0]).toBeCloseTo(0.5);
    expect(ref.y.reduce((sum, v) => sum + v, 0)).toBe(800);
  });

  it('splits violins in two halves, but not with two references', () => {
    const violins = merge('violins');
    expect([of_side(violins, 0)[0].side, of_side(violins, 1)[0].side]).toEqual(['negative', 'positive']);
    expect(merge('violins', 3).layout.violinmode).toBe('group');
    expect(merge('boxes').layout.boxmode).toBe('group');
  });

  it("numbers and tables say what changed", () => {
    const [psnr] = merge('numbers').data;
    expect(psnr).toMatchObject({ mode: 'number+delta', value: 31.4, delta: { reference: 30.4 } });
    const [table] = merge('table').data;
    expect(table.cells.values[1]).toEqual([2.1, expect.stringMatching(/^8\.4 .*← 9\.4/), 3]);
  });

  it("draws what can share axes, and says what can't", () => {
    const merged = merge('curves and a heatmap');
    expect(merged.data.map(type_of).toSorted()).toEqual(['heatmap', 'scatter', 'scatter']);
    expect(merged.not_shared).toEqual(['heatmaps']);
  });
});

describe('every figure of the gallery', () => {
  it.each(Object.keys(gallery))('%s: names that Plotly can use, colors, and figures left as they were', name => {
    for (const count of [1, 2, 3]) {
      const sides = sides_of(gallery[name], count);
      const before = structuredClone(sides);
      const { data } = merge_figures(sides);
      expect(sides).toEqual(before);
      const uids = data.map(trace => trace.uid).filter(Boolean);
      expect(new Set(uids).size).toBe(uids.length);
      // Plotly uses them in CSS selectors
      expect(uids.every(uid => /^[\w-]+$/.test(uid))).toBe(true);
    }
  });

  it('alone, a figure is as its code drew it', () => {
    const figure = gallery['curves without colors, one more in the reference'](0);
    expect(merge_figures([{ id: 'new', label: 'new', color: '#2d72d2', figure }]).data.map(({ name, line }) => [name, line])).toEqual([['train', undefined], ['validation', undefined]]);
  });
});

describe('options', () => {
  it('hides a result, the others keep their style', () => {
    const merged = merge('one curve', 3, { hidden: new Set(['reference 1']) });
    expect(merged.data.map(trace => trace.uid)).toEqual(['reference-2-0', 'new-0']);
    expect(merged.data[0].line.dash).toBe('dot');
  });

  it('an image of the plot says whose each curve is', () => {
    const { data, layout } = merge('one curve', 2, { standalone: true });
    expect(data.map(trace => [trace.name, trace.showlegend])).toEqual([['v1.4', undefined], ['ISP v2', undefined]]);
    expect(layout.showlegend).toBe(true);
  });

  it("washes colors out toward what's behind them: the figure's own background when it says", () => {
    const washed = (name, background) => of_side(merge(name, 2, { background }), 1)[0].marker.color;
    expect(washed('grouped bars', '#1c2127')).not.toBe(washed('grouped bars', '#ffffff'));
    expect(washed('Plotly Express facets', '#1c2127')).toBe(washed('Plotly Express facets', '#ffffff'));
  });

  it('reads the arrays Plotly.py 6 saves in base64', () => {
    const encode = list => ({ dtype: 'f8', bdata: btoa(String.fromCharCode(...new Uint8Array(new Float64Array(list).buffer))) });
    const merged = merge_figures(sides_of(() => ({ data: [curve('p99', undefined, { x: encode([1, 2]), y: encode([3, 4]) })], layout: {} })));
    expect(merged.sides[1].same).toEqual(['p99']);
  });
});
