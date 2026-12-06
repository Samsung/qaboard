import { describe, it, expect } from 'vitest';

import { dragRange } from '../histogram';
import { analyzeImage, binsToRange, highlightFromApp, highlightMask, MASK, rangeToBins } from '../imageAnalysis';
import { histogramEdges } from '../histogramScale';

// An analysis as analyzeImage returns it, with only what the highlight needs: bins of edges[0] to edges[1], evenly
const analysisOf = ({ edges: [lo, top], bins, integers = true, chunks = [], channels = [{ key: 'V' }], channelAt = () => 0, sampled = false, log = null }) => ({
  integers,
  histograms: {
    linear: { edges: Float64Array.from({ length: bins + 1 }, (_, k) => lo + k * (top - lo) / bins), counts: [new Float64Array(bins)] },
    log,
  },
  chunks,
  channels,
  channelAt,
  plan: { sampled },
});

describe('binsToRange / rangeToBins', () => {
  it('maps one bin per value to the values', () => {
    const analysis = analysisOf({ edges: [0, 256], bins: 256 });
    expect(binsToRange(analysis, 10, 20)).toEqual({ lo: 10, hi: 20 });
    expect(rangeToBins(analysis, { lo: 10, hi: 20 })).toEqual([10, 20]);
  });
  it('maps wide bins of integers to the integers in them', () => {
    // 14-bit in 256 bins: 64 values each
    const analysis = analysisOf({ edges: [0, 16383], bins: 256 });
    const range = binsToRange(analysis, 64, 65);
    expect(range.lo).toBe(Math.ceil(64 * 16383 / 256));
    expect(range.hi).toBe(Math.ceil(66 * 16383 / 256) - 1);
    expect(rangeToBins(analysis, range)).toEqual([64, 65]);
  });
  it('maps bins of floats to their edges', () => {
    const analysis = analysisOf({ edges: [0, 1], bins: 256, integers: false });
    const range = binsToRange(analysis, 0, 127);
    expect(range).toEqual({ lo: 0, hi: 0.5 });
    expect(rangeToBins(analysis, range)).toEqual([0, 127]);
  });
  it('clamps ranges out of the histogram', () => {
    const analysis = analysisOf({ edges: [0, 256], bins: 256 });
    expect(rangeToBins(analysis, { lo: -5, hi: 1000 })).toEqual([0, 255]);
  });
  it('maps log bins, and keeps the range when the scale changes', () => {
    const log = { ...histogramEdges(0, 4095, true, true), counts: [] };
    const analysis = analysisOf({ edges: [0, 4096], bins: 512, log });
    const [k0, k1] = rangeToBins(analysis, { lo: 3, hi: 3 }, 'log');
    // one bin per integer for the small values
    expect(binsToRange(analysis, k0, k1, 'log')).toEqual({ lo: 3, hi: 3 });
    const range = binsToRange(analysis, log.edges.length - 3, log.edges.length - 2, 'log');
    expect(range.hi).toBe(4095);
    expect(binsToRange(analysis, ...rangeToBins(analysis, range, 'log'), 'log')).toEqual(range);
  });
});

describe('dragRange', () => {
  it('moves within any number of bins', () => {
    expect(dragRange('move', { range: { lo: 900, hi: 1000 }, value: 0 }, 100, 1023)).toEqual({ lo: 923, hi: 1023 });
    expect(dragRange('move', { range: { lo: 200, hi: 250 }, value: 0 }, 100)).toEqual({ lo: 205, hi: 255 });
  });
});

describe('highlightMask', () => {
  // 4×2 mosaic, R G / G B, channels: R 0, G 1, B 2
  const channels = [{ key: 'R', cell: 'R' }, { key: 'G', cell: 'G' }, { key: 'B', cell: 'B' }];
  const channelAt = (x, y) => [[0, 1], [1, 2]][y % 2][x % 2];
  const data = [10, 20, 30, NaN, 40, 50, 60, 70];
  const chunks = [{ x: 0, y: 0, w: 4, h: 2, data, channels: 1, use: { stats: true } }];

  it('marks the pixels of the channels shown in the range', () => {
    const analysis = analysisOf({ edges: [0, 128], bins: 128, chunks, channels, channelAt });
    const mask = highlightMask(analysis, { lo: 15, hi: 55 }, () => true);
    expect(Array.from(mask.chunks[0].states)).toEqual([MASK.out, MASK.in, MASK.in, MASK.none, MASK.in, MASK.in, MASK.out, MASK.out]);
    expect(mask).toMatchObject({ selected: 4, total: 7, sampled: false });
  });
  it("doesn't highlight the channels hidden", () => {
    const analysis = analysisOf({ edges: [0, 128], bins: 128, chunks, channels, channelAt });
    const mask = highlightMask(analysis, { lo: 0, hi: 100 }, channel => channel.key !== 'G');
    // G: (1, 0), (3, 0), (0, 1), (2, 1)
    expect(Array.from(mask.chunks[0].states)).toEqual([MASK.in, MASK.out, MASK.in, MASK.none, MASK.out, MASK.in, MASK.out, MASK.in]);
  });
  it('needs all the channels shown of color values in the range', () => {
    const rgb = [[10, 200, 10], [10, 10, 10], [200, 200, 200]].flat();
    const analysis = analysisOf({
      edges: [0, 256], bins: 256,
      chunks: [{ x: 0, y: 0, w: 3, h: 1, data: rgb, channels: 3, use: { stats: true } }],
      channels: [{ key: 'R' }, { key: 'G' }, { key: 'B' }],
      channelAt: null,
    });
    expect(Array.from(highlightMask(analysis, { lo: 0, hi: 50 }, () => true).chunks[0].states)).toEqual([MASK.out, MASK.in, MASK.out]);
    // without G
    expect(Array.from(highlightMask(analysis, { lo: 0, hi: 50 }, c => c.key !== 'G').chunks[0].states)).toEqual([MASK.in, MASK.in, MASK.out]);
  });
  it('counts only the pixels of the statistics', () => {
    const analysis = analysisOf({
      edges: [0, 256], bins: 256,
      chunks: [{ x: 0, y: 0, w: 2, h: 1, data: [1, 2], channels: 1, use: { stats: true } }, { x: 0, y: 0, w: 2, h: 1, data: [1, 2], channels: 1, use: { stats: false } }],
      sampled: true,
    });
    expect(highlightMask(analysis, { lo: 0, hi: 1 }, () => true)).toMatchObject({ selected: 1, total: 2, sampled: true });
  });
});

describe('analyzeImage', () => {
  it('keeps what it read, to highlight it', async () => {
    const w = 8;
    const h = 8;
    const values = Array.from({ length: h }, (_, y) => Array.from({ length: w }, (_, x) => 100 * (x % 2) + 10 * (y % 2) + x));
    const getPixels = async (image, region) => ({ values: values.slice(region.y, region.y + region.h).map(row => row.slice(region.x, region.x + region.w)), mode: 'I;16' });
    const analysis = await analyzeImage(getPixels, { url: 'test-keeps-what-it-read' }, { x: 0, y: 0, w, h }, { width: w, height: h }, { kind: 'mono', grouping: 'cfa' });
    expect(analysis.chunks).toHaveLength(1);
    expect(analysis.chunks[0]).toMatchObject({ x: 0, y: 0, w, h });
    const mask = highlightMask(analysis, { lo: 100, hi: 1000 }, () => true);
    // the odd columns
    expect(mask.selected).toBe(32);
    expect(mask.total).toBe(64);
  });
});

describe('analyzeImage, the values not cut', () => {
  // a 12-bit image dark around its center, where the sensor is guessed from a patch of 256x256
  const W = 2000;
  const H = 8;
  const valueAt = x => x < 1800 ? 100 : 4000;
  const getPixels = async (image, region) => ({
    values: Array.from({ length: region.h }, () => Array.from({ length: region.w }, (_, i) => valueAt(region.x + i))),
    mode: 'I;16',
  });
  it('shows the values above the white level guessed from a dark patch', async () => {
    const analysis = await analyzeImage(getPixels, { url: 'test-dark-patch' }, { x: 0, y: 0, w: W, h: H }, { width: W, height: H }, { kind: 'mono', grouping: 'cfa' });
    // guessed again from the values of the view: 12-bit, not 8
    expect(analysis.sensor.bits).toBe(12);
    expect(analysis.range).toEqual([0, 4095]);
    const { edges, counts } = analysis.histograms.linear;
    expect(edges[edges.length - 1]).toBe(4096);
    const last = counts[0].findLastIndex(n => n > 0);
    expect(edges[last]).toBeLessThanOrEqual(4000);
    expect(edges[last + 1]).toBeGreaterThan(4000);
    expect(counts[0][last]).toBe((W - 1800) * H);
    expect(analysis.histograms.log.edges[1]).toBe(1);
  });
});

describe('analyzeImage, computed by the app', () => {
  it('asks for the channels of each pixel of the CFA, and reads only the patch', async () => {
    const reads = [];
    const getPixels = async (image, region) => {
      reads.push(region);
      return { values: Array.from({ length: region.h }, (_, y) => Array.from({ length: region.w }, (_, x) => 100 + 50 * ((region.x + x) % 2) + 10 * ((region.y + y) % 2))), mode: 'I;16' };
    };
    const requests = [];
    const getImageAnalysis = async (image, request) => {
      requests.push(request);
      return {
        region: request.region, channels: 4, integers: true, range: [100, 160],
        stats: [0, 1, 2, 3].map(c => ({ count: 10, mean: 100 + c, std: 1, min: 100, p1: 100, median: 100, p99: 100, max: 160, low: null, high: 0 })),
        histograms: { linear: { edges: [0, 1, 2, 4096], counts: [[0, 0, 10], [0, 0, 10], [0, 0, 10], [0, 0, 10]] }, log: null },
        columns: { length: 0, stride: 4, x: [], mean: [], std: [], min: [], max: [] },
        rows: { length: 0, stride: 4, x: [], mean: [], std: [], min: [], max: [] },
      };
    };
    const analysis = await analyzeImage(getPixels, { url: 'test-app-analysis' }, { x: 0, y: 0, w: 2000, h: 1000 }, { width: 2000, height: 1000 }, { kind: 'mosaic', pattern: 'RGGB', block: 1, grouping: 'cfa' }, { getImageAnalysis });
    expect(reads).toHaveLength(1);
    expect(requests).toHaveLength(1);
    expect(requests[0]).toMatchObject({ region: { x: 0, y: 0, w: 2000, h: 1000 }, layout: { kind: 'cfa', period: 2, plane: 'first' } });
    // R at (0, 0), B at (1, 1)
    const names = analysis.channels.map(c => c.key);
    expect(requests[0].layout.cells.map(c => names[c])).toEqual(['R', 'Gr', 'Gb', 'B']);
    expect(analysis.range).toEqual([0, 4095]);
    expect(analysis.plan).toMatchObject({ sampled: false, server: true });
    expect(analysis.stats[0].signal).toBe(100);
    // the highlight comes from the app too
    const mask = await highlightFromApp(async (image, request) => {
      expect(request).toMatchObject({ lo: 120, hi: 200, shown: [true, false, false, true], layout: requests[0].layout });
      return { x: 0, y: 0, w: 1000, h: 500, scale: 2, inside: new Uint8Array(1), outside: new Uint8Array(1), selected: 5, total: 10 };
    }, { url: 'test-app-analysis' }, analysis, { lo: 120, hi: 200 }, channel => ['R', 'B'].includes(channel.key));
    expect(mask).toMatchObject({ selected: 5, total: 10, sampled: false, chunks: [{ scale: 2, w: 1000 }] });
  });

  it("reads the values itself when the app can't (null)", async () => {
    const reads = [];
    const getPixels = async (image, region) => {
      reads.push(region);
      return { values: Array.from({ length: region.h }, () => Array.from({ length: region.w }, () => 300)), mode: 'I;16' };
    };
    const analysis = await analyzeImage(getPixels, { url: 'test-app-without-analysis' }, { x: 0, y: 0, w: 100, h: 80 }, { width: 100, height: 80 }, { kind: 'mono' }, { getImageAnalysis: async () => null });
    expect(analysis.plan.server).toBeFalsy();
    expect(analysis.chunks).not.toBeNull();
    expect(analysis.stats[0].mean).toBe(300);
  });
});
