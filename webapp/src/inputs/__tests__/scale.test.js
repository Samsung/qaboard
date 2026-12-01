/**
 * The scale of a metadata key's range (inputs/scale.js): guessed from the key's name and values, and the log slider.
 * Run with: cd webapp && npm test -- scale
 */
import { can_log, guess_scale, scale_of, bin_range, nice, SLIDER_STEPS } from '../scale';

const bins = counts => counts.map((count, i) => ({ start: i, end: i + 1, count }));
const facet = fields => ({ key: 'x', type: 'number', min: 1, max: 1000, integers: false, histogram: bins(Array(20).fill(1)), log_histogram: bins(Array(20).fill(1)), ...fields });

describe('the scale of a range', () => {
  test('log only for positive numbers the server sent log bins for', () => {
    expect(can_log(facet())).toBe(true);
    expect(can_log(facet({ log_histogram: undefined }))).toBe(false);
    expect(can_log(facet({ min: 0 }))).toBe(false);
    expect(can_log(facet({ type: 'string' }))).toBe(false);
  });

  test('guessed from the name, or the values spanning decades', () => {
    // camera settings and physical quantities, on 1.5 decades
    for (const key of ['iso', 'ISO_speed', 'analog_gain', 'exposure_time', 'exp_time', 'shutter', 'lux']) {
      expect(guess_scale(facet({ key, min: 100, max: 3200 }))).toBe('log');
    }
    expect(guess_scale(facet({ key: 'width', min: 100, max: 3200 }))).toBe('linear');
    // 3 decades: log whatever the name
    expect(guess_scale(facet({ key: 'width', min: 1, max: 1000 }))).toBe('log');
    // 2 decades, bunched on the left of the linear histogram
    expect(guess_scale(facet({ key: 'width', min: 1, max: 200, histogram: bins([9, 3, ...Array(18).fill(0.1)]) }))).toBe('log');
    expect(guess_scale(facet({ key: 'width', min: 1, max: 200 }))).toBe('linear');
    // without log bins
    expect(guess_scale(facet({ key: 'iso', log_histogram: undefined }))).toBe('linear');
  });

  test('a log slider: evenly spaced in log(value), round values, the ends are the extent', () => {
    const iso = facet({ key: 'iso', min: 100, max: 6400, integers: true });
    const scale = scale_of(iso, 'log');
    expect(scale.kind).toBe('log');
    expect([scale.min, scale.max, scale.histogram]).toEqual([0, SLIDER_STEPS, iso.log_histogram]);
    expect(scale.to_value(0)).toBe(100);
    expect(scale.to_value(SLIDER_STEPS)).toBe(6400);
    // halfway in log: the geometric mean
    expect(scale.to_value(SLIDER_STEPS / 2)).toBe(800);
    expect(scale.to_position(800)).toBe(SLIDER_STEPS / 2);
    expect(scale.to_position(50)).toBe(0);
    expect(scale.to_position(10000)).toBe(SLIDER_STEPS);
    // floats: 3 significant digits
    const exposure = scale_of(facet({ key: 'exposure', min: 0.000125, max: 15 }), 'log');
    expect(exposure.to_value(300)).toBe(nice(Math.exp(Math.log(0.000125) + 0.3 * (Math.log(15) - Math.log(0.000125)))));
    expect(String(exposure.to_value(300)).replace(/^0\.0*/, '').length).toBeLessThanOrEqual(3);
  });

  test('linear without log bins, or when asked', () => {
    const scale = scale_of(facet({ min: 0, max: 50, integers: true, log_histogram: undefined }), 'log');
    expect([scale.kind, scale.min, scale.max, scale.step]).toEqual(['linear', 0, 50, 1]);
    expect(scale.to_value(12.4)).toBe(12);
  });

  test('a bin of integers filters the integers in it', () => {
    const ints = { integers: true };
    expect(bin_range(ints, { start: 3, end: 4 })).toEqual({ min: 3, max: 3 });
    expect(bin_range(ints, { start: 100, end: 255 })).toEqual({ min: 100, max: 254 });
    expect(bin_range(ints, { start: 100, end: 255 }, true)).toEqual({ min: 100, max: 255 });
    expect(bin_range(ints, { start: 118.9, end: 141.4 })).toEqual({ min: 119, max: 141 });
    expect(bin_range({ integers: false }, { start: 0.1, end: 0.2 })).toEqual({ min: 0.1, max: 0.2 });
  });
});
