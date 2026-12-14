// The point clouds the viewer reads, as Open3D, PCL (pypcd4), plyfile and laspy write them:
// tests/fixtures/pointclouds/ (make.py writes them, and expected.json, their points)
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { ascii_columns } from '../cloud';
import { binary_compressed_rows, lzf_decompress } from '../pcd';
import { cloud_format, parseCloud } from '../parse';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/pointclouds');
const read = name => new Uint8Array(fs.readFileSync(path.join(folder, name)));
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected.json'), 'utf8'));
const n = expected.xyz.length;

const expectPositions = (cloud, rows, tolerance = 1e-5) => {
  expect(cloud.count).toBe(rows.length);
  rows.forEach((row, k) => {
    for (let a = 0; a < 3; a++) {
      const value = cloud.positions[3 * k + a] + cloud.origin[a];
      if (Math.abs(value - expected.xyz[row][a] - (cloud.utm?.[a] ?? 0)) > tolerance)
        throw new Error(`point ${row}, axis ${a}: ${value} instead of ${expected.xyz[row][a]}`);
    }
  });
};
const all = expected.xyz.map((_, i) => i);

describe('parseCloud', () => {
  it.each([
    ['open3d.ascii.pcd', 'PCD ascii'],
    ['open3d.binary.pcd', 'PCD binary'],
    ['open3d.binary_compressed.pcd', 'PCD binary_compressed'],
    ['open3d.ascii.ply', 'PLY ascii'],
    ['open3d.binary.ply', 'PLY binary little endian'],
  ])('reads Open3D\'s %s: positions, colors, normals', (name, format) => {
    const cloud = parseCloud(read(name));
    expect(cloud.format).toBe(format);
    expect([cloud.total, cloud.step, cloud.invalid]).toEqual([n, 1, 0]);
    expectPositions(cloud, all);
    expect(Array.from(cloud.rgb)).toEqual(expected.rgb.flat());
    expect(Array.from(cloud.normals.subarray(0, 6))).toEqual([0, 0, 1, 0, 0, 1]);
    expect(cloud.intensity).toBeUndefined();
    expect(cloud.label).toBeUndefined();
  });

  it('reads binary_compressed PCD files with intensity, labels and packed colors, like PCL writes them', () => {
    const cloud = parseCloud(read('pcl.binary_compressed.pcd'));
    expect(cloud.fields).toEqual(['x', 'y', 'z', 'intensity', 'label', 'rgb']);
    expectPositions(cloud, all);
    expect(Array.from(cloud.rgb)).toEqual(expected.rgb.flat());
    expect(Array.from(cloud.label)).toEqual(expected.label);
    cloud.intensity.forEach((v, i) => expect(v).toBeCloseTo(expected.intensity[i], 5));
  });

  it('skips the NaN points of organized clouds', () => {
    const cloud = parseCloud(read('organized.binary.pcd'));
    expect([cloud.total, cloud.invalid]).toEqual([n, expected.nan_rows.length]);
    expectPositions(cloud, all.filter(i => !expected.nan_rows.includes(i)));
  });

  it('reads big endian PLY files with intensity and labels, and skips faces', () => {
    const cloud = parseCloud(read('plyfile.binary_big_endian.ply'));
    expect(cloud.format).toBe('PLY binary big endian');
    expectPositions(cloud, all);
    expect(Array.from(cloud.label)).toEqual(expected.label);
    cloud.intensity.forEach((v, i) => expect(v).toBeCloseTo(expected.intensity[i], 5));
    expect(cloud.rgb).toBeUndefined();
  });

  it('reads LAS files: 16-bit colors, intensity, classification', () => {
    const cloud = parseCloud(read('laspy.las12.las'));
    expect(cloud.format).toBe('LAS 1.2, point format 3');
    expectPositions(cloud, all, 1e-3);
    expect(Array.from(cloud.rgb)).toEqual(expected.rgb.flat());
    expect(Array.from(cloud.label)).toEqual(expected.label.map(l => l + 1));
    expect(cloud.intensity[30]).toBe(Math.floor(expected.intensity[30] * 1000));
  });

  it('keeps the precision of far coordinates (UTM) with an origin', () => {
    const cloud = parseCloud(read('laspy.las14.las'));
    expect(cloud.format).toBe('LAS 1.4, point format 6');
    // z is 120: near enough to 0
    expect(cloud.origin).toEqual([expected.utm[0], expected.utm[1], 0]);
    // float32 positions relative to the origin: millimeters
    expectPositions({ ...cloud, utm: expected.utm }, all, 1e-3);
    expect(Array.from(cloud.label)).toEqual(expected.label.map(l => l + 1));
  });

  it('keeps every Nth point of large clouds', () => {
    for (const name of ['open3d.ascii.pcd', 'open3d.binary_compressed.pcd', 'open3d.ascii.ply', 'laspy.las12.las']) {
      const cloud = parseCloud(read(name), { max_points: 20 });
      expect([cloud.count, cloud.total, cloud.step]).toEqual([20, n, 3]);
      expectPositions(cloud, all.filter(i => i % 3 === 0), 1e-3);
      expect(cloud.rgb.length).toBe(60);
    }
  });

  it('tells the formats apart by their first bytes', () => {
    expect(cloud_format(read('open3d.binary.ply'))).toBe('ply');
    expect(cloud_format(read('laspy.las14.las'))).toBe('las');
    expect(cloud_format(read('open3d.binary.pcd'))).toBe('pcd');
  });

  it('explains what it does not read', () => {
    const laz = read('laspy.las12.las');
    laz[104] |= 0x80;
    expect(() => parseCloud(laz)).toThrow(/LAZ/);
    expect(() => parseCloud('ply\nformat ascii 1.0\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n3 0 1 2\n')).toThrow(/no vertices/);
    expect(() => parseCloud('ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nend_header\n1\n')).toThrow(/No x, y and z/);
  });
});

describe('lzf_decompress', () => {
  it('reads literal runs and back references, and refuses corrupted data', () => {
    // "abcabcabcX": 3 literals, a back reference of 6 bytes, 3 bytes back, then a literal
    const input = new Uint8Array([2, 97, 98, 99, (4 << 5) | 0, 2, 0, 88]);
    expect(new TextDecoder().decode(lzf_decompress(input, 10))).toBe('abcabcabcX');
    expect(() => lzf_decompress(input, 9)).toThrow(/Corrupted/);
    expect(() => lzf_decompress(new Uint8Array([(1 << 5), 5]), 3)).toThrow(/Corrupted/);
  });
});

describe('ascii_columns', () => {
  it('reads numbers as parseFloat does, faster', () => {
    const text = '1e-3 -0.5 +2 1.5E+02 0.1234567890123456789\nnan inf -inf 007 12345678901234567890\n\n';
    const { columns, rows } = ascii_columns(new TextEncoder().encode(text), 0, [0, 1, 2, 3, 4]);
    expect(rows).toBe(2);
    expect(columns.map(c => Array.from(c))).toEqual([
      [1e-3, NaN], [-0.5, Infinity], [2, -Infinity], [150, 7], [0.12345678901234568, 12345678901234567000],
    ]);
  });
});

describe('binary_compressed_rows', () => {
  it('gives the points of binary_compressed files as binary files have them', () => {
    const compressed = binary_compressed_rows(read('open3d.binary_compressed.pcd'));
    const binary = read('open3d.binary.pcd');
    const start = new TextDecoder().decode(binary).indexOf('DATA binary\n') + 'DATA binary\n'.length;
    expect(Array.from(compressed)).toEqual(Array.from(binary.subarray(start)));
  });
});
