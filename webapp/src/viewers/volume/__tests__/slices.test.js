import { describe, expect, it } from 'vitest';

import { clamp_position, contours, format_size, format_value, intensity_stats, label_name, label_stats, lut_of, pane_to_slice, pane_transform, render_labels, render_slice, value_at, label_rgb } from '../slices';

// 4 x 3 x 2 voxels: each says where it is
const dims = [4, 3, 2];
const volume = {
  dims, spacing: [1, 2, 4], slope: 1, inter: 0,
  data: Float32Array.from({ length: 24 }, (_, i) => (i % 4) + 10 * (Math.floor(i / 4) % 3) + 100 * Math.floor(i / 12)),
};
const gray = lut_of('gray');
const reds = rgba => Array.from({ length: rgba.length / 4 }, (_, i) => rgba[4 * i]);

describe('render_slice', () => {
  it('draws each plane through the position, x or y to the right', () => {
    // XY at z=1: rows are y, 100..103, 110..113, 120..123
    expect(reds(render_slice(volume, 'xy', [0, 0, 1], [0, 255], gray))).toEqual([100, 101, 102, 103, 110, 111, 112, 113, 120, 121, 122, 123]);
    // XZ at y=2: rows are z
    expect(reds(render_slice(volume, 'xz', [0, 2, 0], [0, 255], gray))).toEqual([20, 21, 22, 23, 120, 121, 122, 123]);
    // YZ at x=3: columns are y
    expect(reds(render_slice(volume, 'yz', [3, 0, 0], [0, 255], gray))).toEqual([3, 13, 23, 103, 113, 123]);
  });

  it('maps the window to the colormap, clamped, with the file\'s slope and intercept', () => {
    const scaled = { ...volume, slope: 2, inter: -10 };   // 0..3 at y=0, z=0 are -10, -8, -6, -4
    expect(reds(render_slice(scaled, 'xy', [0, 0, 0], [-8, -6], gray)).slice(0, 4)).toEqual([0, 0, 255, 255]);
    expect(reds(render_slice(scaled, 'xy', [0, 0, 0], [-10, -2], gray)).slice(0, 4)).toEqual([0, 63, 127, 191]);
  });

  it('leaves NaN transparent', () => {
    const data = Float32Array.from(volume.data);
    data[1] = NaN;
    const rgba = render_slice({ ...volume, data }, 'xy', [0, 0, 0], [0, 255], gray);
    expect([rgba[3], rgba[7]]).toEqual([255, 0]);
  });
});

// a label map of 4 x 3 x 1: label 1 on two voxels, label 2 next to it
const labels = { dims: [4, 3, 1], spacing: [1, 1, 1], slope: 1, inter: 0, data: Uint8Array.from([
  0, 0, 0, 0,
  0, 1, 1, 2,
  0, 0, 0, 0,
]) };

describe('labels', () => {
  it('fills labels with their color, not the background', () => {
    const rgba = render_labels(labels, 'xy', [0, 0, 0]);
    expect(rgba[3]).toBe(0);
    expect(Array.from(rgba.slice(4 * 5, 4 * 5 + 4))).toEqual([...label_rgb(1), 255]);
    expect(Array.from(rgba.slice(4 * 7, 4 * 7 + 4))).toEqual([...label_rgb(2), 255]);
  });

  it('outlines each label, also at the edge of the slice', () => {
    const outlines = contours(labels, 'xy', [0, 0, 0]);
    // label 1: above and below its two voxels (one segment each), left of them, and the edge shared with label 2
    expect(outlines.get(1)).toEqual([1, 1, 3, 1, 1, 2, 3, 2, 1, 1, 1, 2, 3, 1, 3, 2]);
    // label 2: above, below, and the slice's edge on its right
    expect(outlines.get(2)).toEqual([3, 1, 4, 1, 3, 2, 4, 2, 4, 1, 4, 2]);
    expect([...outlines.keys()]).toEqual([1, 2]);
  });

  it('names labels, those without a name by their number', () => {
    // from YAML, the keys are texts
    expect([1, 2, 3].map(label => label_name({ '1': 'Lesion', '3': ' ' }, label))).toEqual(['Lesion', '2', '3']);
    expect(label_name(undefined, 4)).toBe('4');
    expect(label_name('Lesion', 1)).toBe('1');
  });

  it('counts labels and finds their centers', () => {
    expect(label_stats(labels)).toEqual({ labels: [{ label: 1, count: 2, center: [2, 1, 0] }, { label: 2, count: 1, center: [3, 1, 0] }], more: false });
    expect(label_stats(labels, { most: 1 })).toEqual({ labels: [{ label: 1, count: 2, center: [2, 1, 0] }], more: true });
  });
});

describe('the panes', () => {
  it('keep the voxels\' shape', () => {
    // XZ: 4 voxels of 1 mm by 2 voxels of 4 mm, in 200 x 200: 4 mm x 8 mm, 25 px per mm
    const t = pane_transform(volume, 'xz', { width: 200, height: 200 });
    expect(t).toEqual({ scale_u: 25, scale_v: 100, left: 50, top: 0 });
    expect(pane_to_slice(t, 50 + 25 * 2.5, 150)).toEqual([2.5, 1.5]);
  });

  it('zoom around their center', () => {
    const t = pane_transform(volume, 'xy', { width: 120, height: 120 }, { zoom: 2, center: [0, 0, 0] });
    // 4 mm x 6 mm: 20 px per mm, 40 when zoomed; the middle of voxel 0 0 is in the middle of the pane
    expect(t).toEqual({ scale_u: 40, scale_v: 80, left: 40, top: 20 });
  });

  it('read values where there are voxels', () => {
    expect(value_at(volume, [3, 2, 1])).toBe(123);
    expect(value_at({ ...volume, slope: 2, inter: 1 }, [1, 0, 0])).toBe(3);
    expect(value_at(volume, [4, 0, 0])).toBeUndefined();
    expect(value_at(undefined, [0, 0, 0])).toBeUndefined();
    expect(clamp_position(volume, [9.4, -2, 0.6])).toEqual([3, 0, 1]);
  });
});

describe('intensity_stats', () => {
  it('ignores outliers for the window, not for the range', () => {
    const data = Float32Array.from({ length: 10000 }, (_, i) => i % 100);
    data[0] = 1e6;
    data[1] = NaN;
    const stats = intensity_stats({ data, slope: 1, inter: 0 });
    expect([stats.min, stats.max]).toEqual([0, 1e6]);
    expect(stats.window).toEqual([1, 99]);
  });

  it('gives constant and empty volumes a window', () => {
    expect(intensity_stats({ data: new Uint8Array(100).fill(7), slope: 1, inter: 0 }).window).toEqual([6.5, 7.5]);
    expect(intensity_stats({ data: new Float32Array(10).fill(NaN), slope: 1, inter: 0 }).window).toEqual([0, 1]);
    // mostly background: the percentiles are the same
    const data = new Uint8Array(1000);
    data[5] = 200;
    expect(intensity_stats({ data, slope: 1, inter: 0 }).window).toEqual([0, 200]);
  });
});

describe('formats', () => {
  it('writes values and sizes for people', () => {
    expect([12, 0.123456, 1234.5, 1e-5, 2e7, NaN, undefined].map(format_value)).toEqual(['12', '0.123', '1230', '1.00e-5', '2.00e+7', 'NaN', '']);
    expect(format_size(10, { spacing: [0.5, 0.5, 0.5], unit: 'mm' })).toBe('1.25 mm³');
    expect(format_size(5000, { spacing: [1, 1, 1], unit: '' })).toBe('5,000 mm³');
  });
});
