// The numbers people read: statistics, differences, what tiles show when zoomed out
import { default_window, difference_levels, difference_stats, draw_tile, MISSING, ONLY_FIRST, ONLY_FIRST_COLOR, ONLY_SECOND, plane_levels, plane_stats } from '../plane';

const plane = (width, values) => ({ width, height: values.length / width, data: Float32Array.from(values) });
const [_, inf] = [NaN, Infinity];

describe('plane_stats', () => {
  it('leaves out missing and infinite values, and counts them', () => {
    const stats = plane_stats(plane(3, [1, _, 3, -4, inf, _]));
    expect(stats).toMatchObject({ count: 3, missing: 2, infinite: 1, min: -4, max: 3, mean: 0 });
    expect(stats.rms).toBeCloseTo(Math.sqrt(26 / 3));
  });
  it('has nothing to say without values', () => {
    expect(plane_stats(plane(2, [_, _]))).toMatchObject({ count: 0, missing: 2, min: null, mean: null });
  });
});

describe('default_window', () => {
  it('is the same for all the sides, from the lowest value to the highest', () => {
    expect(default_window([plane_stats(plane(2, [1, 2, 3, 4])), plane_stats(plane(2, [-1, 0, 1, _]))])).toEqual([-1, 4]);
  });
  it("doesn't let an outlier take all the colors", () => {
    const values = Array.from({ length: 10_000 }, (_value, i) => i / 10_000);
    values[77] = 1e30;
    const [low, high] = default_window([plane_stats(plane(100, values))]);
    expect(low).toBeCloseTo(0.01, 2);
    expect(high).toBeCloseTo(0.99, 2);
  });
  it('works without any value, and with only one', () => {
    expect(default_window([plane_stats(plane(1, [_])), undefined])).toEqual([0, 1]);
    expect(default_window([plane_stats(plane(2, [5, 5]))])).toEqual([5, 5]);
  });
});

describe('difference_stats', () => {
  it('is first - second, where both have a value', () => {
    const stats = difference_stats(plane(3, [1, 2, 3, 4, _, _]), plane(3, [1, 5, 2, _, 7, _]));
    expect(stats).toMatchObject({ count: 3, only_first: 1, only_second: 1, missing: 1, differ: 2, largest: -3, at: [1, 0], min: -3, max: 1 });
    expect(stats.mean).toBeCloseTo(-2 / 3);
    expect(stats.rms).toBeCloseTo(Math.sqrt(10 / 3));
  });
  it('says when nothing differs, or nothing can be compared', () => {
    expect(difference_stats(plane(2, [1, 2]), plane(2, [1, 2]))).toMatchObject({ differ: 0, largest: 0, at: null });
    expect(difference_stats(plane(2, [1, _]), plane(2, [_, 2]))).toMatchObject({ count: 0, largest: null, only_first: 1, only_second: 1 });
  });
});

describe('zoomed out', () => {
  it('averages the values there are', () => {
    const level = plane_levels(plane(3, [1, 3, 10, _, 5, _]))(2);
    expect(level).toMatchObject({ width: 2, height: 1 });
    expect([...level.data]).toEqual([3, 10]);
  });
  it('shows the largest difference of a cell, with its sign, and first the values only one side has', () => {
    const size = 8;
    const a = Array.from({ length: size * size }, () => 1);
    const b = [...a];
    a[9] = -4;
    a[10] = 3;
    b[63] = _;
    a[56] = _;
    const levels = difference_levels(plane(size, a), plane(size, b));
    expect(Math.abs(levels(8).data[0])).toBe(Infinity);
    expect([...levels(4).data]).toEqual([-5, 0, ONLY_SECOND, ONLY_FIRST]);
  });
});

describe('draw_tile', () => {
  const lut = Uint8Array.from({ length: 768 }, (_value, i) => Math.floor(i / 3));
  const colors = ({ pixels }) => Array.from({ length: pixels.length / 4 }, (_value, i) => Array.from(pixels.subarray(4 * i, 4 * i + 3)));
  it('goes from the first color to the last, and shows missing values as such', () => {
    const tile = draw_tile(plane_levels(plane(4, [0, 10, 20, _]))(1), { x: 0, y: 0, window: [0, 10], lut });
    expect(colors(tile)).toEqual([[0, 0, 0], [255, 255, 255], [255, 255, 255], MISSING[1]]);
  });
  it('says who has a value, in a difference', () => {
    const tile = draw_tile(difference_levels(plane(2, [1, 2]), plane(2, [_, 2]))(1), { x: 0, y: 0, window: [-1, 1], lut, is_difference: true });
    expect(colors(tile)).toEqual([ONLY_FIRST_COLOR, [128, 128, 128]]);
  });
});
