// The number lists of batches show for the default metric. Run with: cd webapp && npm test -- metricHeadline
import { describe, expect, it } from "vitest";
import { aggregateTarget, headlineAggregate } from "../metricGroups";

describe('headlineAggregate', () => {
  const aggregated = { tests_average: 6.5, tests_sum: 13, psnr_average: 43.1, psnr_median: 44, psnr_sum: 344.8 };
  it('gives the total of metrics that add up, e.g. test counts', () => {
    expect(headlineAggregate({ key: 'tests', aggregation: 'sum' }, aggregated)).toMatchObject({ value: 13, sum: true, prefix: '' });
  });
  it('gives the average of the others', () => {
    for (const aggregation of [undefined, null, 'average', 'unknown'])
      expect(headlineAggregate({ key: 'psnr', aggregation }, aggregated)).toEqual({ value: 43.1, aggregation: 'average', sum: false, prefix: 'avg ' });
  });
  it('gives the median of metrics that ask for it', () => {
    expect(headlineAggregate({ key: 'psnr', aggregation: 'median' }, aggregated)).toEqual({ value: 44, aggregation: 'median', sum: false, prefix: 'median ' });
  });
  it('gives nothing without the value', () => {
    expect(headlineAggregate({ key: 'halo' }, aggregated)).toBeNull();
    expect(headlineAggregate({ key: 'tests', aggregation: 'sum' }, undefined)).toBeNull();
  });
});

describe('aggregateTarget', () => {
  const psnr = { key: 'psnr', target: 40, smaller_is_better: false, scale: 1, suffix: ' dB' };
  it('says if the value misses the target, whichever way is better', () => {
    expect(aggregateTarget(psnr, 39.9)).toEqual({ misses: true, text: 'misses the target, ≥ 40 dB' });
    expect(aggregateTarget(psnr, 40)).toEqual({ misses: false, text: 'meets the target, ≥ 40 dB' });
    expect(aggregateTarget({ ...psnr, smaller_is_better: true }, 39.9).misses).toBe(false);
  });
  it("compares before the metric's scale, and shows the target after it", () => {
    const wer = { key: 'wer', target: 0.05, smaller_is_better: true, scale: 100, suffix: '%' };
    expect(aggregateTarget(wer, 0.06)).toEqual({ misses: true, text: 'misses the target, ≤ 5%' });
    expect(aggregateTarget(wer, 0.04).misses).toBe(false);
  });
  it("doesn't take rounding errors for misses", () => {
    expect(aggregateTarget({ key: 'loss', target: 0.1, smaller_is_better: true }, (0.1 + 0.1 + 0.1) / 3).misses).toBe(false);
  });
  it('knows targets of 0', () => {
    const errors = { key: 'errors', target: 0, smaller_is_better: true };
    expect(aggregateTarget(errors, 0).misses).toBe(false);
    expect(aggregateTarget(errors, 0.25).misses).toBe(true);
  });
  it('says nothing without a target, a direction or a value, nor for totals', () => {
    expect(aggregateTarget({ ...psnr, target: undefined }, 39)).toBeNull();
    expect(aggregateTarget({ ...psnr, smaller_is_better: null }, 39)).toBeNull();
    expect(aggregateTarget(psnr, undefined)).toBeNull();
    expect(aggregateTarget({ ...psnr, aggregation: 'sum' }, 39)).toBeNull();
    expect(aggregateTarget({}, undefined)).toBeNull();
  });
});
