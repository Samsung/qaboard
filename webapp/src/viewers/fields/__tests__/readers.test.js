// The files the viewer reads, compared with what the usual libraries read in them: tests/fixtures/fields/ (make.py writes
// the files, and expected.json)
import fs from 'node:fs';
import path from 'node:path';

import { position_at } from '../grid';
import { NOT_A_FIELD } from '../not_a_field';
import { open_field } from '../readers';
import { is_tiff_field } from '../tiff_kind';

// geotiff only needs it to decompress in several threads, which we don't ask
vi.mock('web-worker', () => ({ default: class {} }));

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/fields');
const read = name => new Uint8Array(fs.readFileSync(path.join(folder, name))).slice().buffer;
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected.json'), 'utf8'));
const numbers = data => Array.from(data, v => (v !== v ? null : Number.isFinite(v) ? v : v > 0 ? 'inf' : '-inf'));

const close = value => (typeof value === 'number' ? expect.closeTo(value, 4) : value);

describe('open_field', () => {
  it.each(Object.keys(expected))('reads %s', async name => {
    const want = expected[name];
    const file = await open_field(read(name));
    expect(want.datatype ?? file.variables[0].datatype).toBe(file.variables[0].datatype);
    for (const { variable: wanted, at, shape, values } of want.planes) {
      const variable = file.variables.find(({ name: found }) => found === wanted);
      expect(variable, `the variable ${wanted}`).toBeDefined();
      expect([variable.height, variable.width]).toEqual(shape);
      const { data } = await variable.read(at);
      expect(numbers(data)).toEqual(values.map(close));
    }
    const [first] = want.planes;
    const shown = file.variables.find(({ name: found }) => found === first.variable);
    expect(shown.unit).toBe(want.unit ?? undefined);
    const { grid } = await shown.read(first.at);
    for (const [column, row, coordinates] of want.positions ?? [])
      expect(position_at(grid, column, row).map(({ name: axis, text }) => [axis, parseFloat(text.replace('−', '-'))]))
        .toEqual(Object.entries(coordinates).map(([axis, value]) => [axis, expect.closeTo(value, 4)]));
    file.close?.();
  });

  it.each([
    ['refused.objects.npy', /Python objects \(pickle\)/],
    ['refused.records.npy', /named fields/],
    ['refused.one_dimension.npy', /1 dimension, \(4,\)/],
    ['refused.text.npy', /text/],
    ['refused.compressed.fits', /compressed \(fpack\)/],
  ])('says why it refuses %s', async (name, message) => {
    await expect(open_field(read(name))).rejects.toThrow(message);
  });

  it('shows the other arrays of a .npz, and says which it leaves', async () => {
    const { variables, refused } = await open_field(read('numpy.compressed.npz'));
    expect(variables.map(({ name }) => name)).toEqual(['pressure', 'speed']);
    expect(refused).toEqual([expect.stringMatching(/^name: /)]);
  });

  it('says when a file is cut, or is something else', async () => {
    await expect(open_field(read('numpy.float32.little.npy').slice(0, 150))).rejects.toThrow(/The file is cut/);
    await expect(open_field(new TextEncoder().encode('<html>').buffer)).rejects.toThrow(NOT_A_FIELD);
  });
});

describe('is_tiff_field', () => {
  it.each([
    ['rasterio.tiled.tif', true], ['rasterio.lzw.tif', true], ['rasterio.zstd.tif', true], ['rasterio.rotated.tif', true],
    ['image.rgb.tif', false], ['image.gray16.tif', false], ['numpy.bool.npy', false],
  ])('%s: %s', (name, is_field) => {
    expect(is_tiff_field(new Uint8Array(read(name)))).toBe(is_field);
  });
  it('asks for the directory when it is further in the file', () => {
    const bytes = new Uint8Array(read('rasterio.zstd.tif'));
    const { offset } = is_tiff_field(new Uint8Array(bytes).subarray(0, 16));
    // where GDAL writes it: the test only cuts the bytes
    expect(is_tiff_field(bytes.subarray(offset), offset, bytes.subarray(0, 16))).toBe(true);
  });
});
