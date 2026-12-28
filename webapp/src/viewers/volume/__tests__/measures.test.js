import { describe, expect, it } from 'vitest';

import { format_mean, measure_labels } from '../measures';
import { label_stats } from '../slices';

const map = (data, dims = [4, 2, 1]) => {
  const labels = { dims, data: Uint8Array.from(data) };
  return { ...labels, ...label_stats(labels) };
};
const image = { dims: [4, 2, 1], slope: 2, inter: -10, data: Float32Array.from([1, 2, 3, 4, 5, 6, 7, NaN]) };

describe('measure_labels', () => {
  it("measures the image in each label, with the file's slope, and the overlap with the ground truth", async () => {
    const labels = map([1, 1, 0, 0, 2, 2, 2, 2]);
    const truth = map([1, 0, 0, 0, 0, 2, 2, 3]);
    const measures = await measure_labels(image, labels, truth);
    // -8 and -6
    expect(measures[1]).toEqual({ mean: -7, std: 1, dice: 2 * 1 / (2 + 1) });
    // 0, 2, 4: NaN isn't a value
    expect(measures[2].mean).toBeCloseTo(2);
    expect(measures[2].std).toBeCloseTo(Math.sqrt(8 / 3));
    expect(measures[2].dice).toBeCloseTo(2 * 2 / (4 + 2));
    // only in the ground truth
    expect(measures[3]).toEqual({ mean: undefined, std: undefined, dice: 0 });
  });

  it('has no Dice without a ground truth, and measures nothing across grids', async () => {
    const labels = map([1, 1, 0, 0, 0, 0, 0, 0]);
    expect(await measure_labels(image, labels)).toEqual({ 1: { mean: -7, std: 1, dice: undefined } });
    const other = map([1, 1, 0, 0], [4, 1, 1]);
    expect(await measure_labels(image, other, labels)).toEqual({ 1: { mean: undefined, std: undefined, dice: undefined } });
  });
});

describe('format_mean', () => {
  it('has the digits the deviation leaves meaningful', () => {
    expect(format_mean({ mean: 1234.56, std: 87.3 })).toBe('1235 ± 87');
    expect(format_mean({ mean: 35.123, std: 1.234 })).toBe('35.1 ± 1.2');
    expect(format_mean({ mean: 0.51234, std: 0.0213 })).toBe('0.512 ± 0.021');
    expect(format_mean({ mean: 7, std: 0 })).toBe('7 ± 0');
    expect(format_mean({ mean: 1.5e-5, std: 2e-6 })).toBe('1.50e-5 ± 2.0e-6');
    expect(format_mean({ mean: undefined })).toBe('');
    expect(format_mean(undefined)).toBe('');
  });
});
