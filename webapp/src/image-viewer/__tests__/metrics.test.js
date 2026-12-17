import { describe, it, expect } from 'vitest';

import {
  AGGREGATIONS, CONTEXT_BELOW, DEFAULT_AGGREGATION, DIFF_METHODS, FAINTEST, colorPosition, deltaE2000, diffAt, diffLegend, errorAmount,
  formatDiffValue, normalizeDiff, renderDiff, scaleAmount, srgbToLab, yiqDistance, YIQ_MAX,
} from '../metrics';
import { colorAt } from '../colormaps';


describe('srgbToLab', () => {
  it('converts the primaries and the extremes like the references', () => {
    const close = (actual, expected) => actual.forEach((v, i) => expect(v).toBeCloseTo(expected[i], 1));
    close(srgbToLab(255, 255, 255), [100, 0, 0]);
    close(srgbToLab(0, 0, 0), [0, 0, 0]);
    close(srgbToLab(255, 0, 0), [53.24, 80.09, 67.20]);
    close(srgbToLab(0, 0, 255), [32.30, 79.19, -107.86]);
  });
});


describe('deltaE2000', () => {
  // From the test data of Sharma, Wu and Dalal, "The CIEDE2000 color-difference formula" (2005)
  const pairs = [
    [[50, 2.6772, -79.7751], [50, 0, -82.7485], 2.0425],
    [[50, 3.1571, -77.2803], [50, 0, -82.7485], 2.8615],
    [[50, 2.8361, -74.0200], [50, 0, -82.7485], 3.4412],
    [[50, -1.3802, -84.2814], [50, 0, -82.7485], 1.0000],
    [[50, 0, 0], [50, -1, 2], 2.3669],
    [[50, 2.5, 0], [73, 25, -18], 27.1492],
  ];
  it.each(pairs)('%j vs %j is %f', (lab1, lab2, expected) => {
    expect(deltaE2000(lab1, lab2)).toBeCloseTo(expected, 3);
    expect(deltaE2000(lab2, lab1)).toBeCloseTo(expected, 3);
  });

  it('is 0 for the same color', () => {
    expect(deltaE2000([42, 10, -5], [42, 10, -5])).toBe(0);
  });
});


describe('yiqDistance', () => {
  it('goes from 0 to its maximum between black and white', () => {
    expect(yiqDistance([10, 20, 30], [10, 20, 30])).toBe(0);
    // gray levels only differ in luma
    expect(yiqDistance([0, 0, 0], [255, 255, 255])).toBeCloseTo(0.5053 * 255 * 255, 0);
    expect(yiqDistance([255, 0, 0], [0, 0, 255])).toBeLessThan(YIQ_MAX);
  });
});


describe('normalizeDiff', () => {
  it('fills in the setting of the method', () => {
    expect(normalizeDiff({ method: 'absolute' })).toEqual({ method: 'absolute', gain: 4 });
    expect(normalizeDiff({ method: 'deltaE', max: 2 })).toEqual({ method: 'deltaE', max: 2 });
    expect(normalizeDiff({ method: 'exact', max: 2 })).toEqual({ method: 'exact' });
  });

  it('falls back to defaults for invalid settings, e.g. from an old URL', () => {
    expect(normalizeDiff(undefined)).toEqual({ method: 'perceptual', max: 0.05 });
    expect(normalizeDiff({ method: 'ssim' })).toEqual({ method: 'perceptual', max: 0.05 });
    expect(normalizeDiff({ method: 'signed', gain: 'x' })).toEqual({ method: 'signed', gain: 4 });
    expect(normalizeDiff({ method: 'signed', gain: -2 })).toEqual({ method: 'signed', gain: 4 });
  });

  it('keeps the log scale, for methods with a setting', () => {
    expect(normalizeDiff({ method: 'absolute', gain: 8, scale: 'log' })).toEqual({ method: 'absolute', gain: 8, scale: 'log' });
    expect(normalizeDiff({ method: 'perceptual', scale: 'log' })).toEqual({ method: 'perceptual', max: 0.05, scale: 'log' });
    expect(normalizeDiff({ method: 'exact', scale: 'log' })).toEqual({ method: 'exact' });
    expect(normalizeDiff({ method: 'signed', scale: 'linear' })).toEqual({ method: 'signed', gain: 4 });
    expect(normalizeDiff({ method: 'signed', scale: 'sqrt' })).toEqual({ method: 'signed', gain: 4 });
  });

  it('keeps the aggregation, but not the default one', () => {
    expect(DEFAULT_AGGREGATION).toBe('max');
    expect(Object.keys(AGGREGATIONS)).toEqual(['max', 'rms', 'mean']);
    expect(normalizeDiff({ method: 'absolute', aggregation: 'rms' })).toEqual({ method: 'absolute', gain: 4, aggregation: 'rms' });
    expect(normalizeDiff({ method: 'absolute', aggregation: 'max' })).toEqual({ method: 'absolute', gain: 4 });
    expect(normalizeDiff({ method: 'absolute', aggregation: 'median' })).toEqual({ method: 'absolute', gain: 4 });
    // kept for other methods too, for when users come back to "Absolute"
    expect(normalizeDiff({ method: 'exact', aggregation: 'mean' })).toEqual({ method: 'exact', aggregation: 'mean' });
  });

  it('gives back what it is given, normalized (e.g. through a URL)', () => {
    for (const diff of [
      { method: 'absolute', gain: 16, scale: 'log', aggregation: 'rms' },
      { method: 'signed', gain: 2, scale: 'log' },
      { method: 'deltaE', max: 2, aggregation: 'mean' },
      { method: 'exact' },
    ]) {
      expect(normalizeDiff(diff)).toEqual(diff);
      expect(normalizeDiff(JSON.parse(JSON.stringify(normalizeDiff(diff))))).toEqual(diff);
    }
  });

  it('has defaults among the values users can pick', () => {
    for (const method of Object.values(DIFF_METHODS).filter(m => m.setting))
      expect(method.values).toContain(method.default);
  });
});


describe('diffAt', () => {
  it('gives the signed difference per channel, whatever the method', () => {
    for (const method of Object.keys(DIFF_METHODS))
      expect(diffAt({ method }, [100, 50, 0], [90, 60, 0]).delta).toEqual([10, -10, 0]);
  });

  it('measures the difference relative to the setting', () => {
    expect(diffAt({ method: 'absolute', gain: 2 }, [100, 0, 0], [0, 0, 0])).toMatchObject({ value: null, amount: 200 / 255 });
    expect(diffAt({ method: 'absolute', gain: 4 }, [100, 0, 0], [0, 0, 0]).amount).toBe(1);
    const signed = diffAt({ method: 'signed', gain: 1 }, [0, 0, 0], [100, 100, 100]);
    expect(signed.value).toBeCloseTo(-100);
    expect(signed.amount).toBeCloseTo(-100 / 255);
    const delta_e = diffAt({ method: 'deltaE', max: 10 }, [128, 128, 128], [128, 128, 128]);
    expect(delta_e).toMatchObject({ value: 0, amount: 0 });
    expect(diffAt({ method: 'deltaE', max: 1 }, [0, 0, 0], [255, 255, 255]).amount).toBe(1);
    expect(diffAt({ method: 'exact' }, [1, 2, 3], [1, 2, 4])).toMatchObject({ value: 1, amount: 1 });
    expect(diffAt({ method: 'exact' }, [1, 2, 3], [1, 2, 3])).toMatchObject({ value: 0, amount: 0 });
  });

  it('compares transparent pixels as if over white', () => {
    expect(diffAt({ method: 'exact' }, [0, 0, 0, 0], [255, 255, 255, 255]).value).toBe(0);
  });
});


describe('formatDiffValue', () => {
  it('shows each method in its unit', () => {
    expect(formatDiffValue('deltaE', 2.345)).toBe('ΔE 2.35');
    expect(formatDiffValue('perceptual', 0.0123)).toBe('1.23%');
    expect(formatDiffValue('signed', 3)).toBe('Δluma +3.0');
    expect(formatDiffValue('absolute', null)).toBe('');
  });
});


describe('the scale', () => {
  it('is the identity on the linear scale', () => {
    for (const amount of [0, 0.01, 0.5, 1]) {
      expect(scaleAmount(amount)).toBe(amount);
      expect(scaleAmount(amount, 'linear')).toBe(amount);
    }
  });

  it('gives small amounts more of the colors on the log scale, from 0 to 1', () => {
    expect(scaleAmount(0, 'log')).toBe(0);
    expect(scaleAmount(1, 'log')).toBeCloseTo(1, 12);
    const amounts = Array.from({ length: 101 }, (_, i) => i / 100);
    const scaled = amounts.map(amount => scaleAmount(amount, 'log'));
    scaled.slice(1).forEach((value, i) => expect(value).toBeGreaterThan(scaled[i]));
    amounts.slice(1, -1).forEach((amount, i) => expect(scaled[i + 1]).toBeGreaterThan(amount));
    // two decades: 1% shows like 15% on the linear scale
    expect(scaleAmount(0.01, 'log')).toBeCloseTo(0.15, 2);
  });

  it('starts the colors a bit into the colormap', () => {
    expect(colorPosition(0)).toBe(FAINTEST);
    expect(colorPosition(1)).toBe(1);
    expect(colorPosition(2)).toBe(1);
    expect(colorPosition(0.5)).toBeCloseTo(FAINTEST + (1 - FAINTEST) / 2, 12);
  });
});


describe('diffAt on the log scale', () => {
  it('gives the amount as it shows, keeping its sign', () => {
    const linear = diffAt({ method: 'absolute', gain: 1 }, [2, 0, 0], [0, 0, 0]).amount;
    expect(diffAt({ method: 'absolute', gain: 1, scale: 'log' }, [2, 0, 0], [0, 0, 0]).amount).toBeCloseTo(scaleAmount(linear, 'log'), 12);
    const signed = diffAt({ method: 'signed', gain: 1, scale: 'log' }, [0, 0, 0], [10, 10, 10]);
    expect(signed.value).toBeCloseTo(-10, 6);
    expect(signed.amount).toBeCloseTo(-scaleAmount(10 / 255, 'log'), 6);
    expect(diffAt({ method: 'perceptual', scale: 'log' }, [0, 0, 0], [255, 255, 255]).amount).toBe(1);
  });
});


describe('errorAmount', () => {
  it('measures how far apart two pixels are, as a share of the setting, unclamped', () => {
    expect(errorAmount('absolute', [100, 0, 0], [0, 0, 0], 4, undefined)).toBeCloseTo(400 / 255, 12);
    expect(errorAmount('signed', [0, 0, 0], [100, 100, 100], 1, undefined)).toBeCloseTo(100 / 255, 6);
    expect(errorAmount('exact', [1, 1, 1], [1, 1, 2])).toBe(1);
    expect(errorAmount('exact', [1, 1, 1], [1, 1, 1])).toBe(0);
    expect(errorAmount('perceptual', [0, 0, 0], [255, 255, 255], undefined, 0.5)).toBeGreaterThan(1);
  });
});


describe('renderDiff', () => {
  const pixels = (...colors) => new Uint8ClampedArray(colors.flatMap(c => [...c, 255]));
  const render = (diff, a, b) => Array.from(renderDiff(a, b, new Uint8ClampedArray(a.length), diff));

  it('shows identical pixels as a faded gray image, and differences in color', () => {
    const a = pixels([0, 0, 0], [0, 0, 0]);
    const b = pixels([0, 0, 0], [255, 255, 255]);
    const [r0, g0, b0, , r1, g1, b1] = render({ method: 'perceptual', max: 0.1 }, a, b);
    // black, faded: light gray
    expect(r0).toBe(g0);
    expect(g0).toBe(b0);
    expect(r0).toBeGreaterThan(200);
    // saturated: the darkest color of the reversed colormap
    expect(r1 + g1 + b1).toBeLessThan(30);
  });

  it('amplifies the absolute difference per channel', () => {
    expect(render({ method: 'absolute', gain: 2 }, pixels([10, 20, 200]), pixels([20, 20, 0]))).toEqual([20, 0, 255, 255]);
  });

  it('shows where new is brighter in red, darker in blue', () => {
    const [r, , b] = render({ method: 'signed', gain: 4 }, pixels([200, 200, 200]), pixels([100, 100, 100]));
    expect(r).toBeGreaterThan(b);
    const [r2, , b2] = render({ method: 'signed', gain: 4 }, pixels([100, 100, 100]), pixels([200, 200, 200]));
    expect(b2).toBeGreaterThan(r2);
  });

  it('marks any change in red', () => {
    expect(render({ method: 'exact' }, pixels([1, 1, 1]), pixels([1, 1, 2])).slice(0, 3)).toEqual([230, 30, 30]);
  });

  it("starts the colors after the colormap's first one, which looks like the faded image", () => {
    const gray = [128, 128, 128];
    // the smallest difference colored, and one past the setting
    const [faintest, largest] = [[129, 128, 128], [255, 255, 255]].map(other => render({ method: 'deltaE', max: 1 }, pixels(gray), pixels(other)).slice(0, 3));
    const amount = Math.min(1, errorAmount('deltaE', gray, [129, 128, 128], undefined, 1));
    expect(amount).toBeGreaterThanOrEqual(CONTEXT_BELOW);
    // the colormap is reversed: the pale end is its last color
    expect(faintest).not.toEqual(colorAt('inferno', 1));
    expect(faintest).toEqual(colorAt('inferno', 1 - colorPosition(amount)));
    expect(largest).toEqual(colorAt('inferno', 0));
  });

  it('shows small differences on the log scale that the linear one leaves as the faded image', () => {
    const a = pixels([100, 100, 100]);
    const b = pixels([102, 102, 102]);
    const linear = render({ method: 'signed', gain: 1 }, a, b).slice(0, 3);
    const log = render({ method: 'signed', gain: 1, scale: 'log' }, a, b).slice(0, 3);
    // faded gray, then a color: darker in blue
    expect(linear[0]).toBe(linear[2]);
    expect(log[2]).toBeGreaterThan(log[0]);
    // the absolute difference, per channel
    expect(render({ method: 'absolute', gain: 1 }, pixels([1, 0, 0]), pixels([0, 0, 0])).slice(0, 3)).toEqual([1, 0, 0]);
    const [r] = render({ method: 'absolute', gain: 1, scale: 'log' }, pixels([1, 0, 0]), pixels([0, 0, 0]));
    expect(r).toBe(Math.round(255 * scaleAmount(1 / 255, 'log')));
    expect(r).toBeGreaterThan(10);
    expect(render({ method: 'absolute', gain: 1, scale: 'log' }, pixels([255, 0, 0]), pixels([0, 0, 0])).slice(0, 3)).toEqual([255, 0, 0]);
  });

  describe('with a target', () => {
    const target = [100, 100, 100];
    const versus = (diff, a, b) => Array.from(renderDiff(pixels(a), pixels(b), new Uint8ClampedArray(4), diff, null, pixels(target))).slice(0, 3);
    const context = renderDiff(pixels(target), pixels(target), new Uint8ClampedArray(4), { method: 'perceptual' }).slice(0, 3);

    it('shows in red where the first image is further from the target, in blue where it is closer', () => {
      for (const diff of [{ method: 'perceptual' }, { method: 'absolute', gain: 4 }, { method: 'deltaE', max: 5 }, { method: 'signed', gain: 4 }]) {
        const further = versus(diff, [140, 140, 140], [105, 105, 105]);
        expect(further[0]).toBeGreaterThan(further[2] + 30);
        const closer = versus(diff, [105, 105, 105], [140, 140, 140]);
        expect(closer[2]).toBeGreaterThan(closer[0] + 30);
      }
    });

    it("shows the faded target where they're as far, whichever way", () => {
      expect(versus({ method: 'perceptual' }, [120, 120, 120], [80, 80, 80])).toEqual(Array.from(context));
      expect(versus({ method: 'absolute', gain: 4 }, target, target)).toEqual(Array.from(context));
      // both past the setting: as far as it shows
      expect(versus({ method: 'absolute', gain: 4 }, [250, 250, 250], [0, 0, 0])).toEqual(Array.from(context));
    });

    it('shows small differences of the errors on the log scale', () => {
      const a = [102, 102, 102];
      expect(versus({ method: 'signed', gain: 1 }, a, target)).toEqual(Array.from(context));
      const log = versus({ method: 'signed', gain: 1, scale: 'log' }, a, target);
      expect(log[0]).toBeGreaterThan(log[2]);
    });
  });
});


describe('diffLegend', () => {
  it('tells what the last color means', () => {
    expect(diffLegend({ method: 'deltaE', max: 5 })).toMatchObject({ colormap: 'inferno', from: '0', to: 'ΔE 5+' });
    expect(diffLegend({ method: 'absolute', gain: 4 })).toMatchObject({ to: '64+' });
  });

  it('says where the colors start, and the scale', () => {
    expect(diffLegend({ method: 'perceptual' })).toMatchObject({ skip: FAINTEST, reverse: true, log: false });
    expect(diffLegend({ method: 'signed', gain: 4, scale: 'log' })).toMatchObject({ colormap: 'diverging', skip: FAINTEST, from: '−64', to: '+64', log: true });
    expect(diffLegend({ method: 'exact', scale: 'log' })).toMatchObject({ log: false });
  });

  it('tells which image is further from a target', () => {
    expect(diffLegend({ method: 'deltaE', max: 5, scale: 'log' }, { versus: true })).toMatchObject({ colormap: 'diverging', skip: FAINTEST, from: '−ΔE 5', to: '+ΔE 5', log: true });
    expect(diffLegend({ method: 'absolute', gain: 4 }, { versus: true })).toMatchObject({ colormap: 'diverging', from: '−64', to: '+64' });
  });
});
