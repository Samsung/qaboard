import { describe, it, expect } from 'vitest';

import { colorAt, colormap, colormapNames, cssGradient } from '../colormaps';
import { srgbToLab } from '../metrics';

const lightness = ([r, g, b]) => srgbToLab(r, g, b)[0];

describe('the colormaps', () => {
  it('have 256 colors', () => {
    for (const name of colormapNames) expect(colormap(name)).toHaveLength(256 * 3);
  });

  describe('diverging', () => {
    const colors = Array.from({ length: 256 }, (_, i) => colorAt('diverging', i / 255));
    const lightnesses = colors.map(lightness);

    it('goes from blue to red, lightest in the middle', () => {
      const [first, last] = [colors[0], colors[255]];
      expect(first[2]).toBeGreaterThan(first[0]);
      expect(last[0]).toBeGreaterThan(last[2]);
      const lightest = Math.max(...lightnesses);
      expect(Math.min(lightnesses[127], lightnesses[128])).toBeGreaterThan(lightest - 1);
      expect(lightest).toBeGreaterThan(90);
    });

    // even in CAM02-UCS: in CIELAB, close
    it('gets darker at each step away from the middle, as fast on each side', () => {
      for (let i = 1; i < 128; i++) {
        expect(lightnesses[i]).toBeGreaterThanOrEqual(lightnesses[i - 1] - 0.5);
        expect(lightnesses[255 - i]).toBeGreaterThanOrEqual(lightnesses[256 - i] - 0.5);
      }
      for (let i = 0; i < 128; i++) expect(Math.abs(lightnesses[i] - lightnesses[255 - i])).toBeLessThan(6);
    });
  });
});

describe('cssGradient', () => {
  const stops = gradient => gradient.match(/rgb\(\d+,\d+,\d+\)/g);
  const rgb = ([r, g, b]) => `rgb(${r},${g},${b})`;

  it('goes through the colormap', () => {
    const all = stops(cssGradient('inferno', { stops: 4 }));
    expect(all).toHaveLength(5);
    expect(all[0]).toBe(rgb(colorAt('inferno', 0)));
    expect(all[4]).toBe(rgb(colorAt('inferno', 1)));
    expect(stops(cssGradient('inferno', { stops: 4, reverse: true }))).toEqual([...all].reverse());
  });

  it('starts the colors `skip` into the colormap', () => {
    const skipped = stops(cssGradient('inferno', { stops: 4, skip: 0.2 }));
    expect(skipped[0]).toBe(rgb(colorAt('inferno', 0.2)));
    expect(skipped[4]).toBe(rgb(colorAt('inferno', 1)));
    const reversed = stops(cssGradient('inferno', { stops: 4, skip: 0.2, reverse: true }));
    expect(reversed[0]).toBe(rgb(colorAt('inferno', 0.8)));
    expect(reversed[4]).toBe(rgb(colorAt('inferno', 0)));
  });

  it('skips from the center of the diverging colormap, on both sides', () => {
    const skipped = stops(cssGradient('diverging', { stops: 4, skip: 0.2 }));
    expect(skipped[0]).toBe(rgb(colorAt('diverging', 0)));
    expect(skipped[1]).toBe(rgb(colorAt('diverging', 0.5 - 0.5 * (0.2 + 0.8 * 0.5))));
    // the middle stays the center's color
    expect(skipped[2]).toBe(rgb(colorAt('diverging', 0.5)));
    expect(skipped[3]).toBe(rgb(colorAt('diverging', 0.5 + 0.5 * (0.2 + 0.8 * 0.5))));
    expect(skipped[4]).toBe(rgb(colorAt('diverging', 1)));
  });
});
