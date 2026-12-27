// The volumes the viewer reads, as nibabel writes them: tests/fixtures/volumes/ (make.py writes them, and
// expected.json, their voxels)
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, expect, it } from 'vitest';

import { MAX_VOXELS, parse_header, parseNifti, VolumeError } from '../nifti';
import { tasks } from '../tasks';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/volumes');
const read = name => new Uint8Array(fs.readFileSync(path.join(folder, name)));
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected.json'), 'utf8'));

describe('parseNifti', () => {
  it.each(Object.keys(expected))('reads %s like nibabel', async name => {
    const want = expected[name];
    const volume = await parseNifti(read(name));
    expect(volume.dims).toEqual(want.shape);
    volume.spacing.forEach((size, i) => expect(size).toBeCloseTo(want.zooms[i], 6));
    expect(volume.datatype).toBe(want.datatype);
    expect(volume.unit).toBe(want.unit);
    expect(volume.version).toBe(want.version ?? 1);
    expect(volume.volumes).toBe(want.volumes ?? 1);
    expect(volume.data.length).toBe(want.values.length);
    expect(volume.slope).toBeCloseTo(want.slope ?? 1, 4);
    // float32 slopes: nibabel scales with more digits. null: NaN
    const off = want.values.flatMap((value, i) => {
      const read_value = volume.data[i] * volume.slope + volume.inter;
      const same = value === null ? Number.isNaN(read_value) : Math.abs(read_value - value) <= 1e-6 * Math.max(1, Math.abs(value));
      return same ? [] : [`voxel ${i}: ${read_value} instead of ${value}`];
    });
    expect(off).toEqual([]);
  });

  it('reads the files whether the server decompressed them or not', async () => {
    const gzipped = read('nibabel.float32.nii.gz');
    const a = await parseNifti(gzipped);
    const b = await parseNifti(new Uint8Array(zlib.gunzipSync(gzipped)));
    expect(Array.from(b.data)).toEqual(Array.from(a.data));
    // an ArrayBuffer, as requests give
    const c = await parseNifti(gzipped.buffer.slice(gzipped.byteOffset, gzipped.byteOffset + gzipped.byteLength));
    expect(Array.from(c.data)).toEqual(Array.from(a.data));
  });

  it('says what it doesn\'t read', async () => {
    await expect(parseNifti(read('nibabel.rgb.nii'))).rejects.toThrow(/doesn't read RGB voxels/);
    await expect(parseNifti(read('nibabel.pair.hdr'))).rejects.toThrow(/NIfTI pair/);
    await expect(parseNifti(new TextEncoder().encode('{"not": "a volume, but long enough to be one"}'.repeat(20)))).rejects.toThrow(/not a NIfTI file/);
    await expect(parseNifti(new Uint8Array(0))).rejects.toThrow(/not a NIfTI file/);
    await expect(parseNifti(new Uint8Array(zlib.gzipSync('some text, gzipped')))).rejects.toThrow(/not a NIfTI file/);
    await expect(parseNifti(read('nibabel.rgb.nii'))).rejects.toBeInstanceOf(VolumeError);
  });

  it('says when a file is cut short, gzipped or not', async () => {
    const whole = read('nibabel.int32.nii');
    await expect(parseNifti(whole.subarray(0, whole.length - 40))).rejects.toThrow(/cut short: it has 50 of its 60 voxels/);
    const gzipped = read('nibabel.float32.nii.gz');
    await expect(parseNifti(gzipped.subarray(0, gzipped.length - 30))).rejects.toThrow(/cut short|decompress/);
  });

  it('refuses volumes too large to show, before reading their voxels', async () => {
    const bytes = read('nibabel.int32.nii').slice(0, 352);
    const view = new DataView(bytes.buffer);
    [1024, 1024, 600].forEach((n, i) => view.setInt16(42 + 2 * i, n, true));
    expect(1024 * 1024 * 600).toBeGreaterThan(MAX_VOXELS);
    await expect(parseNifti(bytes)).rejects.toThrow(/too large to show: 1024 × 1024 × 600 voxels.*up to 512 × 512 × 512/);
  });

  it('reads 2D images as one slice, and missing voxel sizes as 1', async () => {
    const bytes = read('nibabel.int32.nii');
    const view = new DataView(bytes.buffer, bytes.byteOffset);
    view.setInt16(40, 2, true);        // dim[0]: 2 dimensions
    view.setFloat32(76 + 4, 0, true);  // pixdim[1]
    const header = parse_header(bytes);
    expect(header.dims).toEqual([5, 4, 1]);
    expect(header.spacing).toEqual([1, 0.75, 1]);
  });
});

describe('the parse task', () => {
  it('gives intensities their range and window', async () => {
    const volume = await tasks.parse({ buffer: read('nibabel.int16.scaled.nii') });
    const values = expected['nibabel.int16.scaled.nii'].values;
    expect(volume.stats.min).toBeCloseTo(Math.min(...values), 0);
    expect(volume.stats.max).toBeCloseTo(Math.max(...values), 0);
    expect(volume.stats.window[0]).toBeGreaterThanOrEqual(volume.stats.min);
    expect(volume.stats.window[1]).toBeLessThanOrEqual(volume.stats.max);
    expect(volume.stats.window[1]).toBeGreaterThan(volume.stats.window[0]);
  });

  it('gives label maps their labels', async () => {
    const labels = await tasks.parse({ buffer: read('nibabel.labels.uint8.nii.gz'), kind: 'labels' });
    // x >= 2: +1, y >= 2: +2, in 5 x 4 x 3 voxels
    expect(labels.labels).toEqual([
      { label: 1, count: 18, center: [3, 1, 1] },
      { label: 2, count: 12, center: [1, 3, 1] },
      { label: 3, count: 18, center: [3, 3, 1] },
    ]);
    expect(labels.more).toBe(false);
  });

  it('rounds label maps saved as floats', async () => {
    const labels = await tasks.parse({ buffer: read('nibabel.float32.nii.gz'), kind: 'labels' });
    expect(labels.data).toBeInstanceOf(Uint8Array);
    expect(labels.data[2]).toBe(Math.round(expected['nibabel.float32.nii.gz'].values[2]));
    expect(labels.data[11]).toBe(0);  // NaN
  });
});
