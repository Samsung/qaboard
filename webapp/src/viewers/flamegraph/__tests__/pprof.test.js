/**
 * pprof profiles, on the fixtures of qaboard/flamegraphs.py's read_pprof (tests/test_flamegraphs.py), with the same
 * expected values. Run with: cd webapp && npm test -- pprof
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import { gzipSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';

import { decodeProfileBytes, parseProfile, selectTree } from '../formats';
import { findPath } from '../profile';

const fixture = name => new Uint8Array(readFileSync(resolve(cwd(), '../tests/fixtures/flamegraphs', name)));
const read = async (bytes, path) => parseProfile(await decodeProfileBytes(bytes), path);
const stacks = tree => {
  const found = {};
  const walk = (node, names) => {
    if (node.self) found[names.join(';')] = node.self;
    node.children.forEach(child => walk(child, [...names, child.name]));
  };
  walk(tree, []);
  return found;
};

describe('pprof', () => {
  it("reads Go's CPU profiles", async () => {
    const profile = await read(fixture('go-cpu.pb.gz'), 'cpu.pb.gz');
    expect(profile).toMatchObject({ format: 'pprof', unit: 'nanoseconds' });
    const tree = selectTree(profile);
    expect(tree.value).toBe(720_000_000);
    expect(findPath(tree, 'all;runtime.main;main.main;main.handle;main.parse').self).toBe(370_000_000);
    // inlined functions are frames, outermost first
    expect(Object.keys(stacks(tree)).some(stack => stack.endsWith('main.render;strings.(*Builder).WriteByte;strings.(*Builder).copyCheck'))).toBe(true);
  });

  it('shows the last sample type by default, and locations without symbols', async () => {
    const heap = fixture('heap.pprof');
    const profile = await read(heap, 'heap.pprof');
    expect(profile.unit).toBe('bytes');
    expect(stacks(selectTree(profile))).toEqual({ 'main;decode;[libz.so.1]': 1024 });
    // whatever the name, gzipped or not
    expect(stacks(selectTree(await read(gzipSync(heap), 'cpu.out')))).toEqual({ 'main;decode;[libz.so.1]': 1024 });

    // default_sample_type: alloc_space, the string 1
    const allocations = await read(new Uint8Array([...heap, 14 << 3, 1]), 'heap.pprof');
    expect(stacks(selectTree(allocations))).toEqual({
      'main;decode;[libz.so.1]': 4096, 'main;decode': 2048, 'main;0xbeef': -5, 'main;0xffffffff81000010': 7,
    });
  });

  it('says when a file is not a profile, or is cut short', async () => {
    const heap = fixture('heap.pprof');
    await expect(read(heap.slice(0, -3), 'heap.pprof')).rejects.toThrow(/cut short/);
    await expect(read(new Uint8Array([0x10, 0x01, 0xff]), 'model.pb.gz')).rejects.toThrow(/not a pprof profile/);
  });
});
