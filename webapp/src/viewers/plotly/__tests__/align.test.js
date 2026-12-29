import { describe, expect, it } from 'vitest';
import { align_figures } from '../align';
import { gallery } from '../gallery';
import { same_points } from '../hover';

const align = (name, count = 2) => align_figures(Array.from({ length: count }, (_, r) => gallery[name](r)));
const include = (figure, key) => figure.layout[key].autorangeoptions?.include;

describe('figures side by side', () => {
  it.each(['one curve', 'stacked bars', 'stacked areas', 'violins', 'boxes', 'histogram of samples', 'dates'])('%s: their y axes include the values of all', name => {
    const [new_, ref] = align(name);
    expect(include(new_, 'yaxis')).toHaveLength(2);
    expect(include(ref, 'yaxis')).toEqual(include(new_, 'yaxis'));
  });

  it('stacks: the range of their totals', () => {
    // 3 + 6 + 9
    expect(include(align('stacked bars')[0], 'yaxis')[1]).toBeCloseTo(18 * 1.05);
  });

  it('subplots that moved are aligned with their own, and zoom with them', () => {
    const [new_, ref] = align('subplots, moved in the reference');
    // Loss: first in the new figure, second in the reference
    expect(include(ref, 'yaxis2')).toEqual(include(new_, 'yaxis'));
    expect(include(ref, 'yaxis')).toEqual(include(new_, 'yaxis4'));
    expect(ref.axes).toMatchObject({ xaxis: 'xaxis4', xaxis2: 'xaxis', xaxis3: 'xaxis2' });
    expect(new_.axes).toBeUndefined();
    expect(ref.curves).toEqual([3, 0, 1]);
  });

  it('bars: the same categories at the same places', () => {
    const [new_, ref] = align('grouped bars');
    for (const { layout } of [new_, ref])
      expect(layout.xaxis).toMatchObject({ categoryarray: ['read', 'write', 'scan', 'new', 'old'], range: [-0.5, 4.5] });
  });

  it('the same curve has the same color, one more in the reference has its own', () => {
    const [, ref] = align('curves without colors, one more in the reference');
    expect(ref.data.map(trace => [trace.name, trace.line?.color])).toEqual([['warmup', '#2ca02c'], ['train', '#1f77b4'], ['validation', '#ff7f0e']]);
  });

  it('the same values have the same colors', () => {
    const [new_, ref] = align('heatmap');
    expect([new_.data[0].zmin, new_.data[0].zmax]).toEqual([ref.data[0].zmin, ref.data[0].zmax]);
    expect(new_.data[0].zmax).toBe(0.9);
    const [a, b] = align('points colored by a value');
    expect([a.data[0].marker.cmin, a.data[0].marker.cmax]).toEqual([b.data[0].marker.cmin, b.data[0].marker.cmax]);
  });

  it('radars, 3D scenes and gauges have the same ranges', () => {
    const [radar, radar_ref] = align('radar');
    expect(radar.layout.polar.radialaxis.autorangeoptions.include).toEqual([2, 5]);
    expect(radar_ref.layout.polar).toEqual(radar.layout.polar);
    const [scene, scene_ref] = align('3D trajectory');
    expect(scene.layout.scene.yaxis).toEqual(scene_ref.layout.scene.yaxis);
    expect(align('numbers').map(({ data }) => data[1].gauge.axis.range)).toEqual([[0, 22.5], [0, 22.5]]);
  });

  it("leaves a figure's own range when the others don't have one", () => {
    const line = { data: [{ x: [0, 1], y: [0, 1] }] };
    const [a, b] = align_figures([{ ...line, layout: { yaxis: { range: [0, 9] } } }, { ...line, layout: {} }]);
    expect(a.layout.yaxis.range).toEqual([0, 9]);
    expect(b.layout.yaxis.autorangeoptions).toBeUndefined();
    const [c, d] = align_figures([[0, 9], [-1, 5]].map(range => ({ ...line, layout: { yaxis: { range } } })));
    expect([c.layout.yaxis.range, d.layout.yaxis.range]).toEqual([[-1, 9], [-1, 9]]);
  });

  it.each(Object.keys(gallery))("%s: doesn't change the figures", name => {
    const figures = [gallery[name](0), gallery[name](1), gallery[name](2)];
    const before = structuredClone(figures);
    expect(align_figures(figures)).toHaveLength(3);
    expect(figures).toEqual(before);
  });
});

describe('values at the pointer, in all the figures', () => {
  const gd = trace => ({ data: [{ x: [9], y: [9] }, trace] });
  const at = (point, trace) => same_points([{ curveNumber: 0, pointNumber: 1, ...point }], [7], gd(trace), [3, 7]);

  it('the same curve, at the same x or the closest', () => {
    expect(at({ x: 20 }, { x: [0, 10, 20], y: [1, 2, 3] })).toEqual([{ curveNumber: 1, pointNumber: 2 }]);
    expect(at({ x: 12 }, { x: [0, 10, 20], y: [1, 2, 3] })).toEqual([{ curveNumber: 1, pointNumber: 1 }]);
    expect(at({ x: '2026-01-02' }, { x: ['2026-01-01', '2026-01-02'], y: [1, 2] })).toEqual([{ curveNumber: 1, pointNumber: 1 }]);
  });

  it("nothing where the other figure has nothing", () => {
    expect(at({ x: 500 }, { x: [0, 10, 20], y: [1, 2, 3] })).toEqual([]);
    expect(at({ x: 'old' }, { type: 'bar', x: ['read', 'write'], y: [1, 2] })).toEqual([]);
    expect(same_points([{ curveNumber: 0, pointNumber: 0, x: 0 }], [7], gd({ x: [0] }), [3, 4])).toEqual([]);
  });

  it('the same cell of a heatmap', () => {
    expect(at({ x: 3, y: 2, pointNumber: [2, 3] }, { type: 'heatmap', z: [[1]] })).toEqual([{ curveNumber: 1, pointNumber: [2, 3] }]);
  });
});
