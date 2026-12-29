// The MRC maps the viewer reads, as mrcfile writes them: tests/fixtures/volumes/ (make_mrc.py writes them, and
// expected_mrc.json, their voxels)
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { parseVolume } from '../mrc';
import { tasks } from '../tasks';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/volumes');
const read = name => new Uint8Array(fs.readFileSync(path.join(folder, name)));
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected_mrc.json'), 'utf8'));
// a copy with some 32-bit words of the header changed (the specification counts them from 1)
const changed = (name, words, { little_endian = true } = {}) => {
  const bytes = read(name);
  for (const [word, value] of Object.entries(words)) new DataView(bytes.buffer, bytes.byteOffset).setInt32(4 * (word - 1), value, little_endian);
  return bytes;
};

describe('parseVolume', () => {
  it.each(Object.keys(expected))('reads %s like mrcfile', async name => {
    const want = expected[name];
    const volume = await parseVolume(read(name));
    expect(volume.dims).toEqual(want.shape);
    volume.spacing.forEach((size, i) => expect(size).toBeCloseTo(want.spacing[i], 5));
    expect([volume.unit, volume.datatype, volume.volumes]).toEqual([want.unit, want.datatype, 1]);
    expect(Array.from(volume.data)).toEqual(want.values);
  });

  it('still reads NIfTI files', async () => {
    expect((await parseVolume(read('nibabel.float32.nii.gz'))).unit).toBe('mm');
    expect((await parseVolume(read('nibabel.float64.nifti2.nii.gz'))).version).toBe(2);
  });

  it('finds the byte order without the machine stamp', async () => {
    const big = changed('mrcfile.float32.big_endian.mrc', { 54: 0 });
    expect((await parseVolume(big)).data[1]).toBe(0.25);
  });

  it("reads IMOD's unsigned bytes, and the first volume of a stack", async () => {
    const signed = await parseVolume(changed('mrcfile.int8.mrc', { 39: 1146047817, 40: 1 }));
    const unsigned = await parseVolume(changed('mrcfile.int8.mrc', { 39: 1146047817, 40: 0 }));
    expect([signed.data[0], unsigned.data[0], unsigned.datatype]).toEqual([-3, 253, 'uint8']);
    const stack = await parseVolume(changed('mrcfile.float32.big_endian.mrc', { 23: 401, 10: 1 }, { little_endian: false }));
    expect([stack.dims, stack.volumes]).toEqual([[5, 4, 1], 3]);
  });

  it("says what it doesn't read, and when a file is cut short", async () => {
    await expect(parseVolume(read('mrcfile.complex64.mrc'))).rejects.toThrow(/doesn't read complex64 voxels/);
    await expect(parseVolume(read('mrcfile.int16.extended.mrc').subarray(0, 1200))).rejects.toThrow(/cut short: it has 8 of its 60 voxels/);
    await expect(parseVolume(new TextEncoder().encode('Memory Configuration\n'))).rejects.toThrow(/nor an MRC map/);
    await expect(parseVolume(new TextEncoder().encode('Memory Configuration\n'.repeat(100)))).rejects.toThrow(/nor an MRC map/);
  });

  it('makes what the viewer draws, and nothing a worker can\'t send', async () => {
    const volume = await tasks.parse({ buffer: read('mrcfile.float32.zxy.map') });
    expect(volume.stats.window).toHaveLength(2);
    expect(() => structuredClone(volume)).not.toThrow();
  });
});
