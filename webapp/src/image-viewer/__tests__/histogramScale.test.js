import { describe, it, expect } from 'vitest';

import { axisOf, binOf, countSorted, histogramEdges, logTicks } from '../histogramScale';

describe('histogramEdges', () => {
  it('has one bin per integer, or 512 bins', () => {
    expect(Array.from(histogramEdges(0, 255, true).edges)).toHaveLength(257);
    const { edges } = histogramEdges(0, 65535, true);
    expect(edges).toHaveLength(513);
    expect([edges[0], edges[512]]).toEqual([0, 65536]);
  });
  it('has log bins, one per integer for the small values', () => {
    const { edges, c } = histogramEdges(0, 65535, true, true);
    expect(c).toBe(1);
    expect(Array.from(edges.slice(0, 4))).toEqual([0, 1, 2, 3]);
    expect(edges[edges.length - 1]).toBe(65536);
    for (let k = 1; k < edges.length; k++) expect(edges[k]).toBeGreaterThan(edges[k - 1]);
  });
  it('shows 4 decades of floats under their max', () => {
    const { edges, c } = histogramEdges(0, 1, false, true);
    expect(c).toBeCloseTo(1e-4);
    expect(edges[edges.length - 1]).toBe(1);
  });
  it('has no log scale for negative values', () => {
    expect(histogramEdges(-1, 1, false, true)).toBeNull();
  });
});

describe('the axis', () => {
  it('places values on a log scale, 0 included', () => {
    const axis = axisOf({ edges: [0, 9999], c: 1 });
    expect(axis.at(0)).toBe(0);
    expect(axis.at(99)).toBeCloseTo(0.5);
    expect(axis.valueAt(0.5)).toBeCloseTo(99);
  });
  it('finds bins and counts sorted values', () => {
    const edges = [0, 1, 2, 10, 100];
    expect(binOf(edges, 5)).toBe(2);
    expect(binOf(edges, 1000)).toBe(3);
    expect(Array.from(countSorted([0, 0, 1, 5, 9.9, 10, 500], edges))).toEqual([2, 1, 2, 2]);
  });
  it('labels decades', () => {
    expect(logTicks(0, 4096, 1)).toEqual([0, 1, 10, 100, 1000]);
    expect(logTicks(0, 100, 1, 12)).toEqual([0, 1, 2, 5, 10, 20, 50, 100]);
  });
});
