// The number lists of batches show for the default metric. Run with: cd webapp && npm test -- metricHeadline
import { describe, expect, it } from "vitest";
import { headlineAggregate } from "../metricGroups";

describe('headlineAggregate', () => {
  const aggregated = { tests_average: 6.5, tests_sum: 13, psnr_average: 43.1, psnr_sum: 344.8 };
  it('gives the total of metrics that add up, e.g. test counts', () => {
    expect(headlineAggregate({ key: 'tests', aggregation: 'sum' }, aggregated)).toEqual({ value: 13, sum: true });
  });
  it('gives the average of the others', () => {
    expect(headlineAggregate({ key: 'psnr' }, aggregated)).toEqual({ value: 43.1, sum: false });
  });
  it('gives nothing without the value', () => {
    expect(headlineAggregate({ key: 'halo' }, aggregated)).toBeNull();
    expect(headlineAggregate({ key: 'tests', aggregation: 'sum' }, undefined)).toBeNull();
  });
});
