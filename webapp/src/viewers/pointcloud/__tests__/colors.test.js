import { describe, expect, it } from 'vitest';

import { color_labels, color_normals, color_values, format_value, label_counts, label_css, lut_of, nice_step, value_range } from '../colors';
import { auto_range_of, colorModes, count_text, sources_of } from '../PointCloudViewer';
import { frame_of } from '../scene';

const cloud = (positions, extra = {}) => ({ positions: Float32Array.from(positions), count: positions.length / 3, origin: [0, 0, 0], ...extra });
const labels = { new: 'new', reference: 'reference' };

describe('colormaps', () => {
  it('colors values from min to max, clamped, and missing values in gray', () => {
    const lut = lut_of('viridis');
    expect(Array.from(lut.subarray(0, 3))).toEqual([68, 1, 84]);       // viridis' dark purple
    expect(Array.from(lut.subarray(765, 768))).toEqual([253, 231, 37]); // ...to yellow
    const out = color_values({ values: Float32Array.from([-5, 0, 10, 20, NaN]), count: 5, range: [0, 10], lut });
    expect(Array.from(out.subarray(0, 3))).toEqual(Array.from(lut.subarray(0, 3)));
    expect(Array.from(out.subarray(3, 6))).toEqual(Array.from(lut.subarray(0, 3)));
    expect(Array.from(out.subarray(6, 9))).toEqual(Array.from(lut.subarray(765)));
    expect(Array.from(out.subarray(9, 12))).toEqual(Array.from(lut.subarray(765)));
    expect(Array.from(out.subarray(12))).toEqual([128, 128, 128]);
    expect(Array.from(lut_of('turbo').subarray(0, 3))).toEqual([35, 23, 27]);
  });

  it('reads every 3rd value of positions for heights, shifted', () => {
    const lut = lut_of('viridis');
    const out = color_values({ values: Float32Array.from([9, 9, 0, 9, 9, 1]), stride: 3, offset: 2, add: 1, count: 2, range: [1, 2], lut });
    expect(Array.from(out)).toEqual([...lut.subarray(0, 3), ...lut.subarray(765)]);
  });

  it('finds ranges without the outliers', () => {
    const values = Float32Array.from({ length: 1000 }, (_, i) => i);
    values[0] = -1e6;
    values[999] = 1e6;
    const [min, max] = value_range([{ values }]);
    expect(min).toBeGreaterThan(0);
    expect(max).toBeLessThan(1000);
    expect(value_range([{ values: Float32Array.from([3, 3]) }])).toEqual([2.5, 3.5]);
    expect(value_range([{ values: Float32Array.from([NaN]) }])).toBeNull();
  });
});

describe('labels and normals', () => {
  it('gives each label the same color everywhere, and counts them', () => {
    const out = color_labels(Float32Array.from([1, 2, 1, NaN]));
    expect(Array.from(out.subarray(0, 3))).toEqual(Array.from(out.subarray(6, 9)));
    expect(Array.from(out.subarray(0, 3))).not.toEqual(Array.from(out.subarray(3, 6)));
    expect(Array.from(out.subarray(9))).toEqual([128, 128, 128]);
    expect(label_css(1)).toBe(label_css(1 + 22));  // 22 colors: Tableau10, then Set3
    expect(label_counts([Float32Array.from([2, 1, 2]), Float32Array.from([1, 2])])).toEqual([{ label: 2, count: 3 }, { label: 1, count: 2 }]);
  });

  it('colors normals by their direction', () => {
    expect(Array.from(color_normals(Float32Array.from([0, 0, 1, -1, 0, 0])))).toEqual([128, 128, 255, 0, 128, 128]);
  });
});

describe('legends', () => {
  it('picks round grid steps and formats values', () => {
    expect([nice_step(10), nice_step(23), nice_step(0.7), nice_step(80)]).toEqual([1, 2, 0.05, 10]);
    expect([format_value(0.123456), format_value(12345.6), format_value(1e-5), format_value(0)]).toEqual(['0.123', '12300', '1.00e-5', '0']);
  });
});

describe('the viewer\'s model', () => {
  it('says how many points are shown', () => {
    expect(count_text({ count: 1234, total: 1234, step: 1, invalid: 0 })).toBe('1,234 points');
    expect(count_text({ count: 5, total: 10, step: 2, invalid: 0 })).toBe('5 of 10 points (every 2nd)');
    expect(count_text({ count: 4, total: 12, step: 3, invalid: 3 })).toBe('4 of 12 points (every 3rd), 3 without coordinates');
    expect(count_text({ count: 1, total: 11, step: 11, invalid: 0 })).toBe('1 of 11 points (every 11th)');
  });

  it('offers the colors the clouds can have', () => {
    const available = clouds => colorModes({ clouds, labels }).filter(m => m.available).map(m => m.value);
    expect(available({ new: cloud([0, 0, 0]) })).toEqual(['cloud', 'height']);
    expect(available({ new: cloud([0, 0, 0], { rgb: new Uint8Array(3), intensity: new Float32Array(1) }), reference: cloud([0, 0, 0]) }))
      .toEqual(['cloud', 'height', 'intensity', 'rgb', 'reference']);
    expect(available({ new: cloud([0, 0, 0]), groundtruth: cloud([0, 0, 0], { label: new Float32Array(1) }) }))
      .toEqual(['cloud', 'height', 'label', 'groundtruth']);
    expect(colorModes({ clouds: {}, labels: { reference: 'fw-26-08' } }).at(-1).label).toBe('Distance to fw-26-08');
  });

  it('puts clouds read with different origins in one frame, with a grid', () => {
    const near = cloud([0, 0, 0, 10, 4, 2]);
    const far = cloud([0, 0, 0, 1, 1, 1], { origin: [500000, 4100000, 0] });
    const frame = frame_of({ new: far, groundtruth: { ...near, origin: [500010, 4100005, 0] } });
    expect(frame.origin).toEqual([500000, 4100000, 0]);
    expect(frame.shifts).toEqual({ groundtruth: [10, 5, 0], new: [0, 0, 0] });
    // the files' origin is far: the axes are at the grid's corner
    expect(frame.axes.at_origin).toBe(false);
    const simple = frame_of({ new: near });
    expect(simple.extent).toEqual([10, 4, 2]);
    expect(simple.grid).toEqual({ step: 1, divisions: 10, size: 10, center: [5, 5, 0] });
    expect(simple.axes).toEqual({ at: [-0, -0, -0], at_origin: true });
  });

  it('colors each cloud with what it has, and finds the range', () => {
    const clouds = { new: cloud([0, 0, 1, 0, 0, 3], { intensity: Float32Array.from([5, 7]) }), groundtruth: cloud([0, 0, 2]) };
    const frame = frame_of(clouds);
    const intensity = sources_of(clouds, frame, 'intensity');
    expect(intensity.groundtruth).toBeNull();
    expect(Array.from(intensity.new.values)).toEqual([5, 7]);
    const height = sources_of(clouds, frame, 'height');
    expect(height.groundtruth).toMatchObject({ stride: 3, offset: 2, add: 0, count: 1 });
    const modes = Object.fromEntries(colorModes({ clouds, labels }).map(m => [m.value, m]));
    const [min, max] = auto_range_of(modes.height, height, ['new', 'groundtruth']);
    expect(min).toBeGreaterThanOrEqual(1);
    expect(max).toBeLessThanOrEqual(3);
    // distances: from 0 to the 95th percentile of the farthest cloud
    const distances = { new: { distances: Float32Array.from([0.5, 2]), stats: { p95: 2 } } };
    const by_distance = sources_of(clouds, frame, 'groundtruth', distances);
    expect(by_distance.groundtruth).toBeNull();
    expect(auto_range_of(modes.groundtruth, by_distance, ['new', 'groundtruth'], distances)).toEqual([0, 2]);
    expect(auto_range_of(modes.groundtruth, by_distance, ['new'], undefined)).toBeNull();
  });
});
